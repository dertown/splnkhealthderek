#!/usr/bin/env python3
"""Generate the view XML, savedsearches.conf, the cache collections and
default/health_queries.json for the HTML pages. Run from the repo root."""
from __future__ import annotations

import json
import re
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[1]
VIEWS = ROOT / "default" / "data" / "ui" / "views"

# ---------------------------------------------------------------------------
# Executive Overview
# ---------------------------------------------------------------------------

# Worst current color per health-report feature across every instance.
Q_HEALTH_BY_FEATURE = r"""
search `exec_health_health_report`
| eval health_val=lower(coalesce(color, "unknown"))
| stats latest(health_val) as health_val by host, feature
| eval score=case(health_val="green", 2, health_val="yellow", 1, health_val="red", 0, 1=1, 1)
| stats min(score) as score, count(eval(score<2)) as unhealthy_hosts by feature
""".strip()

# License usage changes once a day, but four searches read it: the Executive
# license chart and top indexes (live per page load), the areas cache (every 5
# minutes) and the agent findings. The hourly "License usage by day" cache keeps
# one row per complete day and index for 15 days; all four read that instead of
# rescanning license_usage.log. The pages fall back to the live search when the
# cache is stale; the areas and agent caches simply skip the license check until
# the first license cache run.
def license_by_day(window: str = "") -> str:
    return (
        "search `exec_health_license_usage`" + (f" {window}" if window else "") + "\n"
        + r"""| bin _time span=1d
| eval idx=coalesce(idx, "(none)")
| stats sum(b) as bytes by _time idx
| rename idx as index
| table _time, index, bytes"""
    )


# KV Store hands numbers back as strings; tonumber() lets Splunk format _time and
# compare it the same way as the live search does.
LICENSE_CACHED_ROWS = r"""| inputlookup exec_health_cache_license
| eval _time=tonumber(u_time), bytes=tonumber(bytes)
| table _time, index, bytes"""

# Complete days only (the data source ends at @d): a partial "today" would always
# look like a large drop against the 7-day average.
LICENSE_DAILY_TAIL = r"""
| stats sum(bytes) as bytes by _time
| eval daily_GB=bytes/1024/1024/1024
| streamstats window=7 current=f avg(daily_GB) as ma_7d
| eval ma_7d=round(ma_7d, 3), daily_GB=round(daily_GB, 3)
| eval variance_pct=if(ma_7d>0, round(((daily_GB-ma_7d)/ma_7d)*100, 1), 0)
| eval health_score=case(isnull(ma_7d), 2, daily_GB < ma_7d*(1-`exec_health_drop_red_pct`/100), 0, daily_GB < ma_7d*(1-`exec_health_drop_yellow_pct`/100), 1, 1=1, 2)
| eval health_label=case(health_score=0, "RED", health_score=1, "YELLOW", 1=1, "GREEN")
| sort _time"""

Q_LICENSE_DAILY = license_by_day() + LICENSE_DAILY_TAIL
Q_LICENSE_DAILY_CACHED = LICENSE_CACHED_ROWS + LICENSE_DAILY_TAIL

Q_INDEXER_CLUSTER = (
    Q_HEALTH_BY_FEATURE
    + "\n"
    + r"""| stats min(score) as health_score, count as features, count(eval(score<2)) as unhealthy
| where features>0
| eval clustering_status=case(health_score>=2, "GREEN", health_score>=1, "YELLOW", 1=1, "RED")
| eval status_detail=unhealthy." / ".features." features not green"
| appendpipe [
    stats count
    | where count=0
    | eval clustering_status="N/A", health_score=1, status_detail="No health.log events"
]
""".strip()
)

# Hostwide fields are nested JSON (data.cpu_user_pct, data.mem_used in MB).
Q_SHC = r"""
search index=_introspection sourcetype=splunk_resource_usage component=Hostwide
| eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
| stats avg(cpu_pct) as avg_cpu, dc(host) as hosts
| where hosts>0
| eval avg_cpu=round(avg_cpu, 1)
| eval health_score=case(avg_cpu>=90, 0, avg_cpu>=75, 1, 1=1, 2)
| eval shc_status=case(health_score=2, "GREEN", health_score=1, "YELLOW", 1=1, "RED")
| eval status_detail=avg_cpu."% CPU across ".hosts." host(s)"
| appendpipe [
    stats count
    | where count=0
    | eval shc_status="N/A", health_score=1, status_detail="No _introspection data"
]
""".strip()

Q_LIVE = r"""
| tstats count as events where index=`exec_health_idx` earliest=-15m latest=now
| appendpipe [ stats count | where count=0 | eval events=0 ]
| eval events_per_sec=round(events/900, 1)
""".strip()


def live_by_index(earliest: str, window_sec: int) -> str:
    """Events written to each index in a fixed window, with the rate for that window.

    The total row is a second tstats so a head on the busiest indexes does not
    change the estate total. Hosts and sourcetypes stay blank on that row because
    a sum would count the same host twice.
    """
    return f"""
| tstats count as events, dc(host) as hosts, dc(sourcetype) as sourcetypes, latest(_time) as last_seen where index=`exec_health_idx` earliest={earliest} latest=now by index
| eval events_per_sec=round(events/{window_sec}, 2)
| eval last_event=strftime(last_seen, "%Y-%m-%d %H:%M:%S")
| sort 0 -events
| head 40
| append [
    | tstats count as events where index=`exec_health_idx` earliest={earliest} latest=now
    | appendpipe [ stats count | where count=0 | eval events=0 ]
    | eval index="All indexes", events_per_sec=round(events/{window_sec}, 2)
]
| eval _order=if(index="All indexes", 0, 1)
| sort 0 _order -events
| fields - last_seen _order
| table index, events, events_per_sec, hosts, sourcetypes, last_event
""".strip()


Q_LIVE_BY_INDEX = live_by_index("-15m", 900)
Q_INDEXED_BY_INDEX = live_by_index("-4h", 14400)

TOP_INDEXES_TAIL = r"""
| where _time>=relative_time(now(), "-7d@d")
| stats sum(bytes) as bytes by index
| eval GB=round(bytes/1024/1024/1024, 3)
| sort 0 -GB
| head 10
| table index, GB"""

Q_TOP_INDEXES = license_by_day() + TOP_INDEXES_TAIL
Q_TOP_INDEXES_CACHED = LICENSE_CACHED_ROWS + TOP_INDEXES_TAIL

Q_INTROSPECTION = r"""
search index=_introspection sourcetype=splunk_resource_usage component=Hostwide
| eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
| eval mem_used_gb=round(coalesce('data.mem_used', 0)/1024, 2)
| stats avg(cpu_pct) as avg_cpu_pct, max(cpu_pct) as max_cpu_pct, latest(mem_used_gb) as mem_used_gb by host
| eval avg_cpu_pct=round(avg_cpu_pct, 1), max_cpu_pct=round(max_cpu_pct, 1)
| eval _color_rank=case(max_cpu_pct>=90, 1, max_cpu_pct>=75, 2, 1=1, 3)
| sort 0 -max_cpu_pct
""".strip()

def host_baseline_core(host_clause: str = "") -> str:
    """Per-host 15m volume vs the prior 24h (96 buckets) of the same host.

    - timechart + fillnull + untable zero-fills buckets, so a host that drops to 0
      events still produces a row (tstats alone emits nothing for an empty bucket).
    - Only the newest bucket that closed at least 5 minutes ago is scored, so a
      still-filling bucket or normal indexing lag is never read as a drop.
    Shared by the dashboards and savedsearches.conf so the logic cannot drift.
    """
    where_host = f" {host_clause}" if host_clause else ""
    return (
        f"| tstats count as events where index=`exec_health_idx`{where_host} earliest=-25h@m latest=@m by _time span=15m host\n"
        "| timechart span=15m limit=0 useother=f sum(events) as events by host\n"
        "| fillnull value=0\n"
        "| untable _time host events\n"
        "| where _time+900+300 <= now()\n"
        "| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples by host\n"
        "| eventstats max(_time) as scored_bucket\n"
        "| where _time=scored_bucket\n"
        "| eval sigma=`exec_health_sigma`, mean_vol=round(mean_vol, 1), stdev_vol=round(stdev_vol, 1), lower_bound=round(mean_vol-(sigma*stdev_vol), 1)\n"
        '| eval baseline_state=case(samples<8, "WARMUP", stdev_vol>0 AND events < lower_bound AND mean_vol>10, "ALERT", 1=1, "OK")\n'
        "| eval z_score=if(stdev_vol>0, round((events-mean_vol)/stdev_vol, 2), 0)"
    )


Q_TOPO_ENRICH = r"""
| rex field=source "(?i)(?:^|[^A-Za-z])(?<net_proto>tcp|udp)[:/](?<net_port>\d+)"
| eval net_label=case(
    lower(net_proto)="udp" AND isnotnull(net_port), "UDP:".net_port,
    lower(net_proto)="tcp" AND isnotnull(net_port), "TCP:".net_port,
    1=1, null())
| eval os_class=case(
    match(sourcetype, "(?i)wineventlog|WinHostMon|XmlWinEventLog|^Perfmon|WinRegistry|powershell|^windows:|MSAD:|DhcpSrvLog|^IIS"), "Windows",
    match(source, "(?i)WinEventLog|Perfmon:|\\\\Windows\\\\"), "Windows",
    match(sourcetype, "(?i)^linux_|^osnix|^unix:|^auditd|^journald|^selinux|^secure$|^messages$|^df$|^cpu$|^iostat|^vmstat|^interfaces|^lastlog|^openPorts|^hardware|^netstat|^yum"), "Linux",
    match(source, "(?i)^/var/|^/opt/|^/etc/|^/usr/|^/home/"), "Linux",
    1=1, null())
| eval host_key=if(match(host, "^[0-9.]+$"), host, lower(replace(host, "\..*$", "")))
| append [
    search index=_internal sourcetype=splunkd source=*metrics.log (group=tcpin_connections OR group=udpin_connections)
    | fillnull value="" hostname sourceHost sourceIp
    | eval fwd=lower(trim(coalesce(fwdType, "")))
    | eval conn=lower(trim(coalesce(connectionType, "")))
    | eval forwarder_class=if(group="tcpin_connections", case(
        match(fwd, "^(uf|lwf)$"), "UF",
        match(fwd, "^(full|hf|hwf)$"), "HF",
        1=1, null()), null())
    | eval conn_os=case(match(lower(coalesce(os, "")), "linux"), "Linux", match(lower(coalesce(os, "")), "windows"), "Windows", 1=1, null())
    | eval metrics_net=case(
        group="tcpin_connections" AND isnull(forwarder_class) AND match(conn, "raw") AND isnum(coalesce(destPort, dest_port)), "TCP:".coalesce(destPort, dest_port),
        group="udpin_connections" AND match("UDP:".coalesce(destPort, dest_port, port), "^UDP:[0-9]+$"), "UDP:".coalesce(destPort, dest_port, port),
        1=1, null())
    | where isnotnull(forwarder_class) OR isnotnull(metrics_net)
    | stats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net by hostname, sourceHost, sourceIp
    | eval host_key=mvappend(hostname, sourceHost, sourceIp)
    | mvexpand host_key
    | where host_key!=""
    | eval host_key=if(match(host_key, "^[0-9.]+$"), host_key, lower(replace(host_key, "\..*$", "")))
    | stats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net by host_key
]
| append [
    | tstats count where (index=_internal OR index=_audit) by host source
    | eval host_key=if(match(host, "^[0-9.]+$"), host, lower(replace(host, "\..*$", "")))
    | eval is_full=if(match(source, "(?i)(web_access|web_service|splunkd_ui_access|mongod|scheduler|license_usage)\.log"), 1, 0)
    | stats max(is_full) as full_instance by host_key
    | eval agent_seen=1
]
| append [
    search (index=_dsclient OR index=_dsappevent) earliest=-30d
    | eval ds_client='data.clientId'
    | where isnotnull(ds_client)
    | eval ds_cx='data.connectionId'
    | rex field=ds_cx "^connection_(?<cx_ip1>[^_]+)_\d+_(?<cx_ip2>[^_]+)_(?<cx_dns>[^_]+)_(?<cx_os>linux|windows|darwin|freebsd|solaris|aix|hpux)"
    | eval ds_ids=mvappend('data.hostname', 'data.instanceName', 'data.dns', 'data.ip', cx_dns, cx_ip1, cx_ip2)
    | eval ds_win=if(match('data.uname', "(?i)^win") OR match('data.serverClassName', "(?i)windows") OR match('data.appName', "(?i)windows") OR cx_os="windows", 1, 0)
    | eval ds_lin=if(match('data.uname', "(?i)^linux") OR match('data.serverClassName', "(?i)linux") OR match('data.appName', "(?i)nix|linux|unix") OR cx_os="linux", 1, 0)
    | stats values(ds_ids) as ds_ids max(ds_win) as ds_win max(ds_lin) as ds_lin by ds_client
    | mvexpand ds_ids
    | where isnotnull(ds_ids) AND ds_ids!=""
    | eval host_key=if(match(ds_ids, "^[0-9.]+$"), ds_ids, lower(replace(ds_ids, "\..*$", "")))
    | stats max(ds_win) as ds_win max(ds_lin) as ds_lin by host_key
    | eval ds_managed=1
]
| append [
    search index=_dsphonehome earliest=-4h
    | eval ds_client='data.clientId'
    | where isnotnull(ds_client)
    | eval ds_cx='data.connectionId'
    | rex field=ds_cx "^connection_(?<cx_ip1>[^_]+)_\d+_(?<cx_ip2>[^_]+)_(?<cx_dns>[^_]+)_(?<cx_os>linux|windows|darwin|freebsd|solaris|aix|hpux)"
    | eval ds_ids=mvappend(cx_dns, cx_ip1, cx_ip2)
    | eval ds_win=if(cx_os="windows", 1, 0), ds_lin=if(cx_os="linux", 1, 0)
    | stats values(ds_ids) as ds_ids max(ds_win) as ds_win max(ds_lin) as ds_lin by ds_client
    | mvexpand ds_ids
    | where isnotnull(ds_ids) AND ds_ids!=""
    | eval host_key=if(match(ds_ids, "^[0-9.]+$"), ds_ids, lower(replace(ds_ids, "\..*$", "")))
    | stats max(ds_win) as ds_win max(ds_lin) as ds_lin by host_key
    | eval ds_managed=1
]
| append [
    search index=_internal sourcetype=splunkd component=ExecProcessor earliest=-24h
    | rex "(?<script_path>/[^ ]+\.(?:py|sh|pl|ps1|bat|exe))"
    | rex field=script_path "/apps/(?<script_app>[^/]+)/bin/(?<script_name>[^/]+)$"
    | where isnotnull(script_app)
    | eval host_key=if(match(host, "^[0-9.]+$"), host, lower(replace(host, "\..*$", "")))
    | stats count as script_runs by host_key script_app script_name
    | stats values(script_app) as script_apps values(script_name) as script_names by host_key
]
| eventstats latest(forwarder_class) as forwarder_class, latest(conn_os) as conn_os, latest(metrics_net) as metrics_net, values(script_apps) as script_apps, values(script_names) as script_names, max(agent_seen) as agent_seen, max(full_instance) as full_instance, max(ds_managed) as ds_managed, max(ds_win) as ds_win, max(ds_lin) as ds_lin by host_key
| eval agent_seen=coalesce(agent_seen, 0), full_instance=coalesce(full_instance, 0), ds_managed=coalesce(ds_managed, 0)
| eval forwarder_class=coalesce(forwarder_class, if(ds_managed=1, "UF", null()))
| eventstats values(os_class) as os_classes by host
| where isnotnull(events)
| eval host_os=case(
    isnotnull(conn_os), conn_os,
    ds_win=1, "Windows",
    ds_lin=1, "Linux",
    isnotnull(mvfind(os_classes, "Windows")), "Windows",
    isnotnull(mvfind(os_classes, "Linux")), "Linux",
    1=1, os_class)
| eval net_label=coalesce(net_label, metrics_net)
| eval ingest_path=case(
    match(sourcetype, "(?i)httpevent|^aws:|^azure:|^gcp:|^google:|kube:container") OR match(source, "^http:[^/]"), "HEC / API / cloud",
    match(sourcetype, "(?i)edge.?processor|ingest.?processor"), "Edge / Ingest Processor",
    match(sourcetype, "(?i)sc4s"), "SC4S",
    forwarder_class="HF", "HF",
    forwarder_class="UF" AND host_os="Windows", "Windows UF",
    forwarder_class="UF", "Linux UF",
    host_os="Windows", "Windows UF",
    isnotnull(net_label), "Other ".net_label,
    1=1, "Other")
""".strip()

Q_TOPO_PATHS = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n| stats sum(events) as events by host, ingest_path, index"
    + "\n| sort 0 -events"
    + "\n| head 100"
    + "\n| rename host as data_source, index as splunk_index"
    + "\n| eval _color_rank=3"
    + "\n| table data_source, ingest_path, splunk_index, events, _color_rank"
)

# Category → network → ingest method → index.
# An IPv4 host becomes its /24. A hostname stays a hostname: this data has no
# address for it, so it is not given a made-up CIDR. Volume is event count.
# The search never reads a HEC token secret.
# A site is one domain, or one IPv4 /16. The domain is the last two labels,
# lowercased, so a server, its parent name, and a different case are one site.
# A short hostname joins that domain when the same server is also seen with it.
Q_TOPO_CLASSIFY = r"""
| eval octets=split(host, ".")
| eval o1=coalesce(tonumber(mvindex(octets,0)), -1), o2=coalesce(tonumber(mvindex(octets,1)), -1), o3=coalesce(tonumber(mvindex(octets,2)), -1), o4=coalesce(tonumber(mvindex(octets,3)), -1)
| eval network=if(mvcount(octets)=4 AND o1>=0 AND o1<=255 AND o2>=0 AND o2<=255 AND o3>=0 AND o3<=255 AND o4>=0 AND o4<=255 AND match(host, "^[0-9.]+"), o1.".".o2.".".o3.".0/24", host)
| eval host_site=lower(trim(coalesce(host, "unknown")))
| eval host_site=replace(host_site, "\.+$", "")
| eval host_site=if(host_site="", "unknown", host_site)
| eval site_labels=split(host_site, ".")
| eval site_n=mvcount(site_labels)
| eval site_last=mvindex(site_labels, -1)
| eval site_short=mvindex(site_labels, 0)
| eval site_ip=if(match(host_site, "^[0-9.]+$") AND site_n=4 AND o1>=0 AND o1<=255 AND o2>=0 AND o2<=255 AND o3>=0 AND o3<=255 AND o4>=0 AND o4<=255, 1, 0)
| eval site_domain=if(site_ip=0 AND site_n>=2 AND match(site_last, "^[a-z]{2,24}$"), mvindex(site_labels, -2).".".site_last, null())
| eval site_join=if(site_ip=1, "ip ".host_site, site_short)
| eventstats values(site_domain) as site_known by site_join
| eval site_domain=if(site_ip=0 AND isnull(site_domain) AND mvcount(site_known)=1, site_known, site_domain)
| eval environment=case(site_ip=1, o1.".".o2.".0.0/16", isnotnull(site_domain) AND site_domain!="", site_domain, 1=1, host_site)
| eval environment=substr(environment, 1, 80)
| fields - host_site site_labels site_n site_last site_short site_ip site_domain site_join site_known
| eval category=case(
    match(sourcetype, "(?i)paloalto|pan:traffic|pan:threat|cisco:asa|cisco:ftd|cisco:firepower|fortinet|fortigate|checkpoint|opsec|pfsense|netscreen|sonicwall|zscaler|meraki|iptables|juniper:firewall"), "Firewall",
    match(source, "(?i)paloalto|fortigate|cisco_asa|checkpoint|firepower"), "Firewall",
    host_os="Windows" OR os_class="Windows", "Windows",
    host_os="Linux" OR os_class="Linux", "Linux",
    1=1, "Other")
| eval endpoint=case(
    match(sourcetype, "(?i)o365|office365|office.365|ms:o365|m365:|exchange:online|sharepoint") OR match(source, "(?i)o365|office365"), "Microsoft 365",
    match(sourcetype, "(?i)azure:|mscs:azure") OR match(source, "(?i)azure"), "Azure",
    match(sourcetype, "(?i)aws:|cloudtrail") OR match(source, "(?i)aws:|cloudtrail"), "AWS",
    match(sourcetype, "(?i)gcp:|google:|googlecloud|gws:") OR match(source, "(?i)gcp:|googlecloud"), "Google Cloud",
    match(sourcetype, "(?i)okta") OR match(source, "(?i)okta"), "Okta",
    match(sourcetype, "(?i)proofpoint") OR match(source, "(?i)proofpoint"), "Proofpoint",
    match(sourcetype, "(?i)salesforce|sfdc:") OR match(source, "(?i)salesforce"), "Salesforce",
    match(sourcetype, "(?i)duo:|cisco:duo") OR match(source, "(?i)duo"), "Cisco Duo",
    match(sourcetype, "(?i)zscaler") OR match(source, "(?i)zscaler"), "Zscaler",
    match(sourcetype, "(?i)crowdstrike|falcon") OR match(source, "(?i)crowdstrike"), "CrowdStrike",
    match(sourcetype, "(?i)sentinelone") OR match(source, "(?i)sentinelone"), "SentinelOne",
    match(sourcetype, "(?i)carbonblack|bit9"), "Carbon Black",
    match(sourcetype, "(?i)github") OR match(source, "(?i)github"), "GitHub",
    match(sourcetype, "(?i)zoom:") OR match(source, "(?i)zoom"), "Zoom",
    match(sourcetype, "(?i)^box:|box:events") OR match(source, "(?i)box.com"), "Box",
    match(sourcetype, "(?i)slack") OR match(source, "(?i)slack"), "Slack",
    match(sourcetype, "(?i)servicenow|snow:") OR match(source, "(?i)servicenow"), "ServiceNow",
    match(sourcetype, "(?i)workday") OR match(source, "(?i)workday"), "Workday",
    match(sourcetype, "(?i)cloudflare") OR match(source, "(?i)cloudflare"), "Cloudflare",
    match(sourcetype, "(?i)akamai") OR match(source, "(?i)akamai"), "Akamai",
    match(sourcetype, "(?i)paloalto|pan:traffic|pan:threat") OR match(source, "(?i)paloalto|pan:"), "Palo Alto NGFW",
    match(sourcetype, "(?i)fortinet|fortigate") OR match(source, "(?i)fortigate"), "Fortinet",
    match(sourcetype, "(?i)cisco:asa|cisco:ftd|cisco:firepower") OR match(source, "(?i)cisco_asa|firepower"), "Cisco Firewall",
    match(sourcetype, "(?i)checkpoint|opsec") OR match(source, "(?i)checkpoint"), "Check Point",
    match(sourcetype, "(?i)apache|access_combined") OR match(source, "(?i)apache"), "Apache",
    match(sourcetype, "(?i)nginx") OR match(source, "(?i)nginx"), "Nginx",
    match(sourcetype, "(?i)kube:|kubernetes") OR match(source, "(?i)kube:"), "Kubernetes",
    match(sourcetype, "(?i)wineventlog|xmlwineventlog|winhostmon|powershell"), "Windows",
    match(sourcetype, "(?i)linux_|auditd|journald|osnix"), "Linux",
    match(sourcetype, "(?i)syslog|sc4s"), "Syslog",
    1=1, coalesce(sourcetype, host, "unknown"))
| eval endpoint=substr(endpoint, 1, 80)
| eval file_src=if(match(source, "^(/|[A-Za-z]:\\\\|(Xml)?WinEventLog|Perfmon|WinHostMon|WinRegistry|MonitorNoHandle|journald:|(ps|df|top|vmstat|iostat|lsof|netstat|who|last|lastlog|cpu|protocol|interfaces|openPorts|package|time|hardware|uptime)$)"), 1, 0)
| eval api_src=if(match(source, "^[A-Za-z][A-Za-z0-9_.+-]*://") AND NOT match(source, "(?i)^(file|monitor|tcp|udp|splunktcp|splunktcps|journald|script|fifo|batch|tail|WinEventLog|perfmon|admon|MonitorNoHandle)://"), 1, 0)
| eval api_prod=if(file_src=0 AND match(endpoint, "^(Microsoft 365|Azure|AWS|Google Cloud|Okta|Proofpoint|Salesforce|Cisco Duo|CrowdStrike|SentinelOne|Carbon Black|GitHub|Zoom|Box|Slack|ServiceNow|Workday|Cloudflare|Akamai)$"), 1, 0)
| eval src_key=if(match(source, ":"), mvindex(split(source, ":"), 0), source)
| eval src_app=if(match(source, "/apps/[^/]+/bin/"), replace(source, "^.*/apps/([^/]+)/bin/.*$", "\\1"), null())
| eval script_hit=if(file_src=0 AND len(src_key)>=8 AND (isnotnull(mvfind(script_apps, "^".src_key."$")) OR isnotnull(mvfind(script_names, "(?i)".src_key))), 1, 0)
| eval script_hit=if(isnotnull(src_app) AND isnotnull(mvfind(script_apps, "^".src_app."$")), 1, script_hit)
| eval ingest_method=case(
    match(sourcetype, "(?i)^stash$"), "Summary (stash)",
    match(sourcetype, "(?i)netflow|ipfix"), "NetFlow / IPFIX",
    match(sourcetype, "(?i)sc4s") OR ingest_path="SC4S", "SC4S",
    (match(coalesce(net_label, ""), "^UDP:") AND (isnotnull(net_proto) OR (file_src=0 AND isnull(forwarder_class)))) OR (match(sourcetype, "(?i)syslog") AND file_src=0 AND isnull(forwarder_class) AND agent_seen=0), "Syslog",
    ingest_path="Edge / Ingest Processor", "Edge Processor",
    match(sourcetype, "(?i)httpevent|kube:container") OR match(source, "(?i)^http:[^/]|firehose"), "HEC",
    api_src=1 OR api_prod=1, "API / modular input",
    match(sourcetype, "^script$") OR script_hit=1, "Scripted / modular input",
    forwarder_class="HF" OR ingest_path="HF", "HF",
    forwarder_class="UF" OR ingest_path="Windows UF" OR ingest_path="Linux UF", "UF",
    file_src=1 AND full_instance=1, "Local input",
    file_src=1, "UF (inferred)",
    match(coalesce(net_label, ""), "^TCP:"), "Other TCP",
    1=1, "Other")
| eval endpoint_kind=if(endpoint==sourcetype OR endpoint==host, "sourcetype", "product")
| eval family=case(endpoint_kind="product", endpoint, match(sourcetype, "^[A-Za-z0-9]+[:_]"), replace(sourcetype, "[:_].*", ""), 1=1, coalesce(sourcetype, "unknown"))
| eval family=substr(family, 1, 40)
""".strip()

Q_TOPO_MAP = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + "\n| stats sum(events) as events by endpoint, endpoint_kind, category, network, ingest_method, index, host"
    + "\n| eventstats sum(events) as endpoint_total by endpoint"
    + "\n| sort 0 endpoint_kind -endpoint_total -events"
    + "\n| streamstats count as ep_rank by endpoint"
    + "\n| where ep_rank<=8"
    + "\n| sort 0 -endpoint_total -events"
    + "\n| head 500"
    + "\n| rename host as data_source, index as splunk_index"
    + "\n| eval _color_rank=3"
    + "\n| table endpoint, endpoint_kind, category, network, ingest_method, splunk_index, data_source, events, _color_rank"
)

# Estate summary. A site is one domain, or an IPv4 /16. A sourcetype family
# is a known product, or the prefix before ":" or "_". The long tail is one
# "Other" node so the counts still include it. The browser drills in from here.
Q_TOPO_MACRO = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + "\n"
    + r"""| eventstats sum(events) as env_total by environment
| eventstats sum(events) as fam_total by family
| eventstats sum(events) as idx_total by index
| sort 0 -env_total environment
| streamstats dc(environment) as env_rank
| sort 0 -fam_total family
| streamstats dc(family) as fam_rank
| sort 0 -idx_total index
| streamstats dc(index) as idx_rank
| eval environment=if(env_rank<=8, environment, "Other sites")
| eval family=if(fam_rank<=8, family, "Other sourcetypes")
| eval splunk_index=if(idx_rank<=8, index, "Other indexes")
| stats sum(events) as events by environment, ingest_method, family, splunk_index
| eventstats sum(events) as env_events by environment
| eventstats sum(events) as fam_events by family
| eventstats sum(events) as idx_events by splunk_index
| eventstats sum(events) as method_events by ingest_method
| sort 0 -events
| head 240
| rename environment as data_source, family as endpoint
| eval _color_rank=3
| table data_source, ingest_method, endpoint, splunk_index, events, env_events, fam_events, idx_events, method_events, _color_rank
"""
)

# The map and the summary in one search. They share the tstats and metrics.log
# pass, so it runs once; topo_view says which rows belong to which.
TOPO_BASE = (
    "| tstats count as events where index=`exec_health_idx` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
)
assert Q_TOPO_MAP.startswith(TOPO_BASE + "\n") and Q_TOPO_MACRO.startswith(TOPO_BASE + "\n")
Q_TOPO_OVERVIEW = (
    TOPO_BASE
    + "\n| appendpipe [\n"
    + Q_TOPO_MAP[len(TOPO_BASE) + 1:].rstrip()
    + '\n    | eval topo_view="map"\n]\n| appendpipe [\n    | where isnull(topo_view)\n'
    + Q_TOPO_MACRO[len(TOPO_BASE) + 1:].rstrip()
    + '\n    | eval topo_view="macro"\n]\n| where isnotnull(topo_view)'
)

# Every host, ingestion path, sourcetype, and index for the zoomable map. Each row
# also carries its site and sourcetype family, so the browser groups and opens them
# without another search. There is no top-N and no Other node.
Q_TOPO_FULL = (
    TOPO_BASE
    + "\n"
    + r"""| eval endpoint=if(match(sourcetype, "(?i)^(wineventlog|xmlwineventlog)$"), coalesce(source, sourcetype), sourcetype)
| eval endpoint=substr(coalesce(endpoint, "unknown"), 1, 80)
| stats sum(events) as events by environment, host, ingest_method, family, endpoint, index, network
| sort 0 -events
| head 20000
| rename host as data_source, index as splunk_index
| table environment, data_source, ingest_method, family, endpoint, splunk_index, network, events
"""
)

Q_TOPO_FOCUS_TREND = (
    "| tstats count as events where index=`exec_health_idx` earliest=-25h@m latest=@m by _time span=15m host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + '\n| eval st_endpoint=substr(coalesce(if(match(sourcetype, "(?i)^(wineventlog|xmlwineventlog)$"), coalesce(source, sourcetype), sourcetype), "unknown"), 1, 80)'
    + '\n| where ("$tok_topo_environment$"="*" OR environment="$tok_topo_environment$") AND ("$tok_topo_ingest$"="*" OR ingest_method="$tok_topo_ingest$") AND ("$tok_topo_family$"="*" OR family="$tok_topo_family$") AND ("$tok_topo_endpoint$"="*" OR st_endpoint="$tok_topo_endpoint$") AND ("$tok_topo_index$"="*" OR index="$tok_topo_index$")'
    + "\n| stats sum(events) as events by _time"
    + "\n| timechart span=15m sum(events) as events"
    + "\n| fillnull value=0 events"
    + "\n| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples"
    + "\n| eval sigma=`exec_health_sigma`"
    + "\n| eval mean=if(samples>=8, round(mean_vol, 1), null())"
    + "\n| eval drop_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol-(sigma*stdev_vol), 1), null())"
    + "\n| eval burst_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol+(sigma*stdev_vol), 1), null())"
    + "\n| eval drop_bound=if(drop_bound<0, 0, drop_bound)"
    + "\n| eval outlier=case("
    + '    samples<8, "WARMUP",'
    + '    stdev_vol>0 AND events < drop_bound AND mean_vol>10, "DROP",'
    + '    stdev_vol>0 AND events > burst_bound AND events>10, "BURST",'
    + '    1=1, "OK")'
    + '\n| eval bucket=strftime(_time, "%Y-%m-%d %H:%M")'
    + "\n| table _time, bucket, events, mean, drop_bound, burst_bound, outlier"
)

Q_TCPIN_PATHS = r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=tcpin_connections
| eval data_source=coalesce(sourceHost, hostname)
| eval receiver=host
| eval fwd=lower(trim(coalesce(fwdType, "")))
| eval connection=case(
    match(fwd, "^(uf|lwf)$"), "UF",
    match(fwd, "^(full|hf|hwf)$"), "HF",
    match(lower(coalesce(connectionType, "")), "raw"), "TCP raw",
    1=1, coalesce(fwdType, connectionType, "s2s"))
| where isnotnull(data_source) AND isnotnull(receiver)
| stats sum(kb) as kb, sum(tcp_eps) as eps by data_source, connection, receiver
| eval kb=round(kb, 1), eps=round(eps, 2)
| sort 0 -kb
| head 80
| eval _color_rank=3
| table data_source, connection, receiver, kb, eps, _color_rank
""".strip()

# Per-source drill-down. tok_data_source is set by clicking data_source in the
# topology table or graph (hidden token latch, no dropdown). tstats cannot
# aggregate index / splunk_server / splunk_server_group, so do not dc(index).
# Main topology searches must not reference this token.
Q_TOPO_SRC_STATS = r"""
| tstats count as events, latest(_time) as last_event, earliest(_time) as first_event, dc(sourcetype) as sourcetypes where index=`exec_health_idx` host="$tok_data_source$"
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| where data_source!="none" AND data_source!="" AND data_source!="*"
| eval age_min=round((now()-last_event)/60, 0)
| eval last_event=strftime(last_event, "%Y-%m-%d %H:%M:%S")
| eval first_event=strftime(first_event, "%Y-%m-%d %H:%M:%S")
| eval _color_rank=if(age_min>(`exec_health_silence_sec`/60), 1, 3)
| table data_source, first_event, last_event, events, sourcetypes, _color_rank
""".strip()

# One data source, 15-minute volume over 25 hours with its rolling mean and spread.
TOPO_SRC_SERIES = r"""| tstats count as events where index=`exec_health_idx` host="$tok_data_source$" earliest=-25h@m latest=@m by _time span=15m
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| where data_source!="none" AND data_source!="" AND data_source!="*"
| timechart span=15m sum(events) as events
| fillnull value=0 events
| streamstats window=96 current=f avg(events) as mean_vol stdev(events) as stdev_vol count as samples"""

Q_TOPO_SRC_TREND = (TOPO_SRC_SERIES + r"""
| eval sigma=`exec_health_sigma`
| eval mean=if(samples>=8, round(mean_vol, 1), null())
| eval drop_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol-(sigma*stdev_vol), 1), null())
| eval burst_bound=if(samples>=8 AND stdev_vol>0, round(mean_vol+(sigma*stdev_vol), 1), null())
| eval drop_bound=if(drop_bound<0, 0, drop_bound)
| table _time, events, mean, drop_bound, burst_bound
""").strip()

Q_TOPO_SRC_OUTLIERS = (TOPO_SRC_SERIES + r"""
| where _time+900+300 <= now()
| eval sigma=`exec_health_sigma`
| eval mean_vol=round(mean_vol, 1), stdev_vol=round(stdev_vol, 1)
| eval drop_bound=round(mean_vol-(sigma*stdev_vol), 1), burst_bound=round(mean_vol+(sigma*stdev_vol), 1)
| eval z_score=if(stdev_vol>0, round((events-mean_vol)/stdev_vol, 2), 0)
| eval outlier=case(
    samples<8, "WARMUP",
    stdev_vol>0 AND events < drop_bound AND mean_vol>10, "DROP",
    stdev_vol>0 AND events > burst_bound AND events>10, "BURST",
    1=1, "OK")
| where outlier="DROP" OR outlier="BURST"
| eval _color_rank=if(outlier="DROP", 1, 2)
| eval bucket=strftime(_time, "%Y-%m-%d %H:%M")
| eval data_source=replace("$tok_data_source$", "[^A-Za-z0-9._:-]", "")
| sort -_time
| table bucket, data_source, events, mean_vol, stdev_vol, z_score, outlier, _color_rank
""").strip()


def heartbeat_learned_core(host_clause: str = "") -> str:
    """Usual gap between a host's _internal events over 7 days.

    tstats emits only buckets that had events, so the gap is the time between
    buckets that actually phoned home. A host needs 48 gaps and 24 hours of
    history. Until then the fixed heartbeat cutoff still applies.
    """
    return heartbeat_learned_stats(host_clause) + "\n" + HEARTBEAT_BANDS


# Runs to now, not @h: current_gap is measured against now(), so stopping at the
# hour would make every host look QUIET late in the hour.
def heartbeat_learned_stats(host_clause: str = "") -> str:
    where_host = f" {host_clause}" if host_clause else ""
    return (
        f"| tstats count where index=_internal{where_host} earliest=-7d@h latest=now by host _time span=5m\n"
        "| sort 0 host _time\n"
        "| streamstats current=f window=1 last(_time) as prev_beat by host\n"
        "| eval gap_sec=if(isnotnull(prev_beat), _time-prev_beat, null())\n"
        "| stats min(_time) as first_bucket, max(_time) as last_bucket, median(gap_sec) as typical_gap, perc95(gap_sec) as p95_gap, count(gap_sec) as samples by host"
    )


HEARTBEAT_BANDS = (
    "| eval history_sec=last_bucket-first_bucket, current_gap=round(now()-last_bucket, 0)\n"
    "| eval typical_gap=round(typical_gap, 0), p95_gap=round(p95_gap, 0)\n"
    "| eval ready=if(samples>=`exec_health_heartbeat_samples` AND history_sec>=86400, 1, 0)\n"
    "| eval bound_sec=if(ready=1, round(max(2*p95_gap, 3*typical_gap), 0), null())\n"
    '| eval heartbeat_band=case(ready=0, "LEARNING", current_gap>bound_sec, "QUIET", 1=1, "ON PATTERN")'
)


# Environment-wide hourly volume for the last 7 days with its predict() bound, latest hour only.
INGEST_PREDICT = r"""| tstats count as count where index=`exec_health_idx` earliest=-7d@h latest=@h by _time span=1h
| timechart span=1h sum(count) as count
| fillnull value=0 count
| predict count as prediction future_timespan=0 holdback=0 upper95=upper lower95=lower algorithm=LLP5
| tail 1"""


def liveness_head(clause: str) -> str:
    """Per host: last indexed data vs last _internal heartbeat, with ages in seconds."""
    return f"| tstats latest(_time) as last_seen where (index=`exec_health_idx` OR index=_internal) {clause} by index host\n" + LIVENESS_AGES


LIVENESS_AGES = r"""| eval kind=if(index="_internal", "heartbeat", "data")
| stats max(eval(if(kind="data", last_seen, null()))) as last_data, max(eval(if(kind="heartbeat", last_seen, null()))) as last_heartbeat by host
| eval data_age_sec=now()-last_data, heartbeat_age_sec=now()-last_heartbeat"""
# Host Heartbeat and the executive rollup must classify hosts the same way.
LIVENESS_STATE = r"""| eval state=case(
    isnull(last_data) AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "HEARTBEAT ONLY",
    data_age_sec > `exec_health_silence_sec` AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "DATA SILENT",
    (isnull(last_heartbeat) OR heartbeat_age_sec > `exec_health_silence_sec`) AND data_age_sec > `exec_health_silence_sec`, "HOST DOWN",
    data_age_sec > 900, "DELAYED",
    1=1, "OK")"""


def season_core(by: str, clause: str = "") -> str:
    """Last complete hour per host or index vs the same hour on earlier days."""
    where = f" {clause}" if clause else ""
    return (
        f"| tstats count as events where index=`exec_health_idx`{where} earliest=-8d@h latest=@h by _time span=1h {by}\n"
        '| eval hour=strftime(_time, "%H"), closed=if(_time<relative_time(now(), "@h"), 1, 0)\n'
        f"| eventstats avg(eval(if(closed=1, events, null()))) as typical, stdev(eval(if(closed=1, events, null()))) as spread, count(eval(closed=1)) as samples by {by} hour\n"
        '| where _time>=relative_time(now(), "-1h@h") AND _time<relative_time(now(), "@h")\n'
        "| eval sigma=`exec_health_sigma`\n"
        "| eval lower=round(typical-(sigma*coalesce(spread, 0)), 1), typical=round(typical, 1), spread=round(coalesce(spread, 0), 1)\n"
        '| eval season_state=case(samples<`exec_health_season_samples`, "LEARNING", spread>0 AND events<lower AND typical>10, "BELOW", 1=1, "OK")'
    )


def host_liveness_findings() -> str:
    """One finding per host: learned heartbeat, stopped input, or the fixed cutoff.

    A learned quiet heartbeat replaces the fixed host-down row. A host that is
    still on its usual cadence, with this hour below that hour's own level and
    events still arriving, is a stopped input. Hosts still learning stay on the
    fixed cutoff and the 24-hour volume check.
    """
    return (
        liveness_head("earliest=-24h latest=now") + """
| eval state=case(isnull(last_data) AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "HEARTBEAT ONLY", data_age_sec > `exec_health_silence_sec` AND heartbeat_age_sec < `exec_health_heartbeat_sec`, "DATA SILENT", (isnull(last_data) OR data_age_sec > `exec_health_silence_sec`) AND (isnull(last_heartbeat) OR heartbeat_age_sec > `exec_health_heartbeat_sec`), "HOST DOWN", 1=1, "OK")
| append [
"""
        + heartbeat_learned_core()
        + """
| eval hb_ready=ready, hb_band=heartbeat_band, hb_gap=current_gap, hb_typical=typical_gap, hb_bound=bound_sec
| fields host hb_ready hb_band hb_gap hb_typical hb_bound
]
| append [
"""
        + season_core("host")
        + """
| eval season_events=events, season_typical=typical, season_lower=lower, season_samples=samples, season_hour=hour, season_band=season_state
| fields host season_events season_typical season_lower season_samples season_hour season_band
]
| stats max(data_age_sec) as data_age_sec, max(heartbeat_age_sec) as heartbeat_age_sec, max(hb_ready) as hb_ready, max(hb_gap) as hb_gap, max(hb_typical) as hb_typical, max(hb_bound) as hb_bound, max(season_events) as season_events, max(season_typical) as season_typical, max(season_lower) as season_lower, values(state) as state, values(hb_band) as hb_band, values(season_band) as season_band, values(season_hour) as season_hour by host
| eval keep_fixed=if(state="DATA SILENT" OR state="HEARTBEAT ONLY" OR state="HOST DOWN", 1, 0)
| eval keep_fixed=if(hb_ready=1 AND hb_band="QUIET", 0, keep_fixed)
| eval keep_fixed=if(hb_ready=1 AND hb_band="ON PATTERN" AND state="HOST DOWN", 0, keep_fixed)
| eval issue=case(hb_band="QUIET", "Heartbeat gap outside this host's usual pattern", hb_band="ON PATTERN" AND season_band="BELOW" AND season_events>0, "Host is phoning home, but this hour is below its usual ingest", keep_fixed=1 AND state="HOST DOWN", "Host down — no heartbeat and no indexed data", keep_fixed=1, "Host data silent while heartbeat is fresh", 1=1, null())
| where isnotnull(issue)
| eval severity="RED", entity=host
| eval evidence=case(hb_band="QUIET", "current_gap_sec="+tostring(hb_gap)+", typical_gap_sec="+tostring(hb_typical)+", bound_sec="+tostring(hb_bound), season_band="BELOW" AND hb_band="ON PATTERN", "hour="+season_hour+", events="+tostring(season_events)+", typical="+tostring(season_typical)+", lower="+tostring(season_lower)+", heartbeat=on pattern", 1=1, "state="+state+", data_age_sec="+tostring(data_age_sec)+", heartbeat_age_sec="+tostring(heartbeat_age_sec))
| eval suggested_fix=case(hb_band="QUIET", "This host's _internal gap is longer than its own usual gap. Check power, network, and splunkd. Do not remove the host from this app.", season_band="BELOW" AND hb_band="ON PATTERN", "The host is still phoning home on its usual cadence, but indexed events for this hour are below the same hour over the last week. Check the input, outputs.conf, and blocked queues. Hosts with fewer than a week of this hour stay on the 24-hour baseline.", state="HOST DOWN", "The host is not phoning home and not sending data. Check power, network, and splunkd. Do not remove the host from this app.", 1=1, "The UF is up but indexed data stopped. Check outputs.conf, blocked queues, sourcetype transforms, and the destination index. Restart the forwarder only after change control.")
| eval fix_type=case(hb_band="QUIET", "runbook_heartbeat_gap", season_band="BELOW" AND hb_band="ON PATTERN", "runbook_host_season", state="HOST DOWN", "runbook_host_down", 1=1, "runbook_uf")
| eval proposed_config=case(hb_band="QUIET" OR state="HOST DOWN", "none — human restores the endpoint", season_band="BELOW" AND hb_band="ON PATTERN", "none — human repairs the forwarder or input", 1=1, "none — human repairs the UF pipeline"), action="Review"
| eval _rank=case(hb_band="QUIET", 1, season_band="BELOW" AND hb_band="ON PATTERN", 2, state="HOST DOWN", 3, 1=1, 4)
| sort 0 _rank host
| head 40
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    )


def index_season_findings() -> str:
    return season_core("index") + r"""
| where season_state="BELOW" AND events>0
| eval issue="Index volume below the usual level for this hour", severity="RED", entity=index, evidence="hour="+hour+", events="+tostring(events)+", typical="+tostring(typical)+", lower="+tostring(lower)+", samples="+tostring(samples), suggested_fix="Compare this index at this hour with the same hour on earlier days. A flat 7-day average can call a normal night a drop. This check does not. An index with fewer than 6 days of this hour stays on the 7-day moving average.", fix_type="runbook_index_season", proposed_config="none — human reviews the index sources", action="Review"
| head 25
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""


# The SC4S error panels must read raw events, which is costly on index=*. tstats
# (index metadata only) first finds the index/sourcetype pairs where SC4S or syslog
# data landed in the same window, and the raw search reads only those. No SC4S data
# searches a name that matches nothing, so it never falls back to every index.
# exec_health_sc4s_idx stays the outer bound an admin can narrow further.
def sc4s_scope(earliest: str = "") -> str:
    window = f" earliest={earliest} latest=now" if earliest else ""
    return (
        "[ | tstats count where index=`exec_health_sc4s_idx` `exec_health_sc4s`" + window
        + " by index sourcetype | fields index sourcetype"
        + ' | appendpipe [ | stats count | where count=0 | eval index="__no_sc4s_data__" ]'
        + " | fields index sourcetype | format ]"
    )


# One row per Edge Processor host that is unhealthy right now: export errors, a queue
# 80% full or more, or events coming in with none going out. The agent finding and
# the Edge Processor alert both read this, so they cannot disagree.
EDGE_UNHEALTHY_ROWS = r"""| mstats max(queue_size_bytes) as queue_size_bytes, max(queue_max_bytes) as queue_max_bytes, rate_sum(export_destination_errors_total) as export_errors_per_sec, rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps where `exec_health_edge_mstats` earliest=-15m latest=now by host
| eval queue_fill_pct=if(queue_max_bytes>0, round(queue_size_bytes/queue_max_bytes*100, 1), null())
| eval export_errors_per_sec=round(coalesce(export_errors_per_sec, 0), 3)
| eval events_in_eps=round(coalesce(events_in_eps, 0), 2), events_out_eps=round(coalesce(events_out_eps, 0), 2)
| where export_errors_per_sec>0 OR queue_fill_pct>=80 OR (events_in_eps>0 AND events_out_eps=0)"""


def dq_agent_findings_core() -> str:
    """Diagnose Splunk Health traffic lights vs learned baselines.

    Emits one row per issue with a suggested fix. Covers ingestion, hosts, HEC,
    instance health, search CPU, SC4S, and Edge. The agent never writes Splunk
    configuration; humans click APPROVE or DISMISS
    before a decision is recorded in dq_agent_approvals.
    """
    host_findings = host_baseline_core() + r"""
| where baseline_state="ALERT"
| eval issue="Host volume below learned 2-sigma bound", severity="RED", entity=host, evidence="events="+tostring(events)+", mean="+tostring(mean_vol)+", lower="+tostring(lower_bound)+", z="+tostring(z_score), suggested_fix="Compare this host's sourcetypes to the prior 24 hours. Repair the stopped monitor, UF outputs.conf, or an index-time filter. Do not suppress the host without change control.", fix_type="runbook_input", proposed_config="none — human repairs the forwarder or input", action="Review"
| head 25
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    hec_findings = hec_state_core() + r"""
| where hec_state="ALERT"
| eval issue="HEC token silent vs learned baseline", severity="RED", entity=token_label, evidence="baseline_eps="+tostring(baseline_eps)+", recent_events="+tostring(recent_events)+", silent_min="+tostring(silent_minutes), suggested_fix="In Splunk Web open Settings > Data inputs > HTTP Event Collector and confirm this input is enabled. Then check the sender, network path, and index routing. Never paste the HEC token secret into this app.", fix_type="runbook_hec", proposed_config="none — human checks the HEC input and sender", action="Review"
| table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
"""
    return (
        r"""
| makeresults
| eval _seed=1
| append [
""" + textwrap.indent(INGEST_PREDICT, "    ") + r"""
    | where isnotnull(lower) AND count < lower
    | eval issue="Ingestion below learned predict() bound", severity="RED", entity="environment", evidence="hour_count="+tostring(count)+", predict="+tostring(round(prediction,0))+", lower="+tostring(round(lower,0)), suggested_fix="Identify which index dropped vs the 7-day seasonal baseline. Check UF/HF phone-home, HEC tokens, and syslog listeners. Do not raise the learned bound to hide a real drop.", fix_type="investigate", proposed_config="none — human investigates the dropped source", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | tstats count as events where index=`exec_health_idx` earliest=-8d@h latest=@h by _time span=1h index
    | appendpipe [
    | eval hour=strftime(_time, "%H")
    | eventstats count(eval(_time<relative_time(now(), "@h"))) as same_hour_samples by index hour
    | streamstats window=168 current=f avg(events) as ma_7d by index
    | where _time >= relative_time(now(), "-1h@h") AND _time < relative_time(now(), "@h")
    | where same_hour_samples<`exec_health_season_samples`
    | eval drop_pct=if(ma_7d>0, round(((ma_7d-events)/ma_7d)*100, 1), 0)
    | where drop_pct >= `exec_health_drop_red_pct` AND ma_7d>10
    | eval issue="Index volume below 7-day moving average", severity="RED", entity=index, evidence="last_hour="+tostring(events)+", ma_7d="+tostring(round(ma_7d,0))+", drop_pct="+tostring(drop_pct)+"%", suggested_fix="Confirm whether this index was expected to be quiet (maintenance, source retirement). If not, check the last forwarder or HEC route that writes here. Macro exec_health_idx can be narrowed after review.", fix_type="runbook_index", proposed_config="optional: Settings > Search macros > exec_health_idx", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
    ]
    | appendpipe [
    | where isnull(issue)
"""
        + index_season_findings().split("\n", 1)[1]
        + """    ]
    | where isnotnull(issue)
]
| append [
"""
        + host_findings
        + "]\n| append [\n"
        + hec_findings
        + "]\n| append [\n"
        + host_liveness_findings()
        + r"""
]
| append [
    search `exec_health_health_report` earliest=-15m
    | eval health_val=lower(coalesce(color, "unknown"))
    | stats latest(health_val) as health_val by host, feature
    | eval score=case(health_val="green", 2, health_val="yellow", 1, health_val="red", 0, 1=1, 1)
    | where score<2
    | eval issue="Instance health feature not GREEN", severity=if(score=0, "RED", "YELLOW"), entity=host." / ".feature, evidence="host="+host+", feature="+feature+", color="+health_val, suggested_fix="On that instance inspect the red or yellow feature (disk, buckets, splunkd). Do not clear or suppress the health report from this dashboard.", fix_type="runbook_instance", proposed_config="none — human inspects the instance feature", action="Review"
    | sort score, host, feature
    | head 25
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | tstats count as events where index=`exec_health_idx` earliest=-15m latest=now
    | appendpipe [ stats count | where count=0 | eval events=0 ]
    | where events=0
    | eval issue="No live indexed events in the last 15 minutes", severity="RED", entity="environment", evidence="events_15m=0", suggested_fix="Check UF/HF phone-home, HEC tokens, syslog listeners, and whether macro exec_health_idx excludes the indexes that should be live.", fix_type="runbook_ingest_live", proposed_config="optional: Settings > Search macros > exec_health_idx", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    | inputlookup exec_health_cache_license
    | eval _time=tonumber(u_time), bytes=tonumber(bytes)
    | where _time>=relative_time(now(), "-8d@d")
    | stats sum(bytes) as bytes by _time
    | eval daily_GB=bytes/1024/1024/1024
    | streamstats window=7 current=f avg(daily_GB) as ma_7d
    | sort 0 -_time
    | head 1
    | eval drop_pct=if(ma_7d>0, round(((ma_7d-daily_GB)/ma_7d)*100, 1), 0)
    | eval health_score=case(isnull(ma_7d), 2, drop_pct>=`exec_health_drop_red_pct`, 0, drop_pct>=`exec_health_drop_yellow_pct`, 1, 1=1, 2)
    | where health_score<2
    | eval issue="Daily ingestion below 7-day moving average", severity=if(health_score=0, "RED", "YELLOW"), entity="environment", evidence="daily_GB="+tostring(round(daily_GB,2))+", ma_7d="+tostring(round(ma_7d,2))+", drop_pct="+tostring(drop_pct)+"%", suggested_fix="Compare indexes and sourcetypes for yesterday vs the prior week. Confirm maintenance or a retired source before treating this as an outage.", fix_type="runbook_license_ma", proposed_config="none — human reviews license usage", action="Review"
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    search index=_introspection sourcetype=splunk_resource_usage component=Hostwide earliest=-15m
    | eval cpu_pct=coalesce('data.cpu_system_pct', 0)+coalesce('data.cpu_user_pct', 0)
    | stats avg(cpu_pct) as avg_cpu, max(cpu_pct) as max_cpu by host
    | eval avg_cpu=round(avg_cpu, 1), max_cpu=round(max_cpu, 1)
    | where max_cpu>=75
    | eval issue="Instance CPU above health bound", severity=if(max_cpu>=90, "RED", "YELLOW"), entity=host, evidence="avg_cpu="+tostring(avg_cpu)+"%, max_cpu="+tostring(max_cpu)+"%", suggested_fix="List expensive searches on this host and pause non-essential scheduled searches after change control. Do not kill user searches from this dashboard.", fix_type="runbook_sh", proposed_config="none — human manages search load", action="Review"
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
    search """
        + sc4s_scope("-15m")
        + " "
        + r"""`exec_health_sc4s` (error OR warn OR fail OR "connection refused" OR hang OR dropped) earliest=-15m
    | stats count as sc4s_issues, dc(sourcetype) as sourcetypes by host
    | where sc4s_issues>0
    | eval issue="SC4S / syslog errors in the last 15 minutes", severity="RED", entity=host, evidence="issues="+tostring(sc4s_issues)+", sourcetypes="+tostring(sourcetypes), suggested_fix="Check the collector process, destination port, TLS, and that the destination index exists. Use this app's SC4S view for the time series.", fix_type="runbook_sc4s", proposed_config="none — human repairs the syslog collector", action="Review"
    | sort 0 -sc4s_issues
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| append [
""" + textwrap.indent(EDGE_UNHEALTHY_ROWS, "    ") + r"""
    | eval issue="Edge / Ingest Processor queue or export unhealthy", severity="RED", entity=host, evidence="queue_fill_pct="+tostring(queue_fill_pct)+", export_errors_per_sec="+tostring(export_errors_per_sec)+", in_eps="+tostring(events_in_eps)+", out_eps="+tostring(events_out_eps), suggested_fix="Inspect Edge pipelines for a blocked destination or a filter that drops everything. Do not clear the queue from this dashboard.", fix_type="runbook_edge", proposed_config="none — human repairs the processor pipeline", action="Review"
    | head 15
    | table issue, severity, entity, evidence, suggested_fix, fix_type, proposed_config, action
]
| where isnull(_seed)
| append [
    search index=_internal sourcetype=splunkd source=*metrics.log group=tcpin_connections earliest=-2h
    | eval entity=coalesce(sourceHost, hostname)
    | eval tool_fwdType=lower(trim(coalesce(fwdType, "")))
    | eval tool_conn=lower(trim(coalesce(connectionType, "")))
    | where isnotnull(entity)
    | stats latest(tool_fwdType) as tool_fwdType, latest(tool_conn) as tool_conn by entity
]
| append [
    search index=_internal sourcetype=splunkd (log_level=ERROR OR log_level=WARN) earliest=-2h
    | eval entity=host
    | where isnotnull(entity)
    | stats count as tool_err_count, latest(component) as tool_err_component by entity
]
| eventstats latest(tool_fwdType) as tool_fwdType, latest(tool_conn) as tool_conn, latest(tool_err_component) as tool_err_component, max(tool_err_count) as tool_err_count by entity
| where isnotnull(issue)
""".strip()
    )


AREA_HOSTS = "Hosts & instances"
AREA_FLOW = "Data flow"
AREA_HEC = "HEC tokens"
AREA_SC4S = "SC4S & Edge"


def _area_row(query: str, area: str, score: str, detail: str) -> str:
    return f'{query.strip()}\n| eval area="{area}", score={score}, detail={detail}\n| table area, score, detail'


def exec_area_rollup() -> str:
    """One row per area: the worst score and the reasons behind it.

    Reuses each detail dashboard's own search so this page cannot disagree with the
    page it summarizes. A null score means "no data" (N/A): it adds a reason but never
    changes the status. The base search window is -15m; pieces needing more set their own.
    """
    rows = [
        _area_row(
            Q_INDEXER_CLUSTER,
            AREA_HOSTS,
            'if(clustering_status="N/A", null(), health_score)',
            '"Health report: ".status_detail',
        ),
        _area_row(Q_SHC, AREA_HOSTS, 'if(shc_status="N/A", null(), health_score)', "status_detail"),
        _area_row(
            host_state_counts("earliest=-24h latest=now")
            + r"""
| stats count as n, sum(eval(if(state="DATA SILENT" OR state="HOST DOWN", hosts, 0))) as silent, sum(eval(if(state="HEARTBEAT ONLY", hosts, 0))) as heartbeat_only, sum(eval(if(state="DELAYED", hosts, 0))) as delayed, sum(hosts) as total
| fillnull value=0 silent, heartbeat_only, delayed, total
| eval with_data=total-heartbeat_only""",
            AREA_HOSTS,
            "case(with_data=0, 0, silent=0, 2, silent/with_data>0.2, 0, 1=1, 1)",
            'silent." of ".with_data." hosts silent or down, ".delayed." delayed, ".heartbeat_only." heartbeat only"',
        ),
        _area_row(
            host_baseline_core() + '\n| stats count as scored, count(eval(baseline_state="ALERT")) as alerts',
            AREA_HOSTS,
            "case(scored=0, null(), alerts>0, 1, 1=1, 2)",
            'alerts." hosts below 24-hour volume baseline"',
        ),
        _area_row(
            r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=queue blocked=true
| stats count as blocked""",
            AREA_HOSTS,
            "null()",
            'blocked." blocked-queue reports"',
        ),
        _area_row(Q_LIVE, AREA_FLOW, "if(events>0, 2, 0)", 'events." events indexed in 15m"'),
        _area_row(
            Q_LICENSE_DAILY_CACHED + "\n| tail 1",
            AREA_FLOW,
            "health_score",
            'daily_GB." GB last complete day, ".variance_pct."% vs 7-day average"',
        ),
        _area_row(
            r"""
| tstats count where index=`exec_health_idx` earliest=-4h@h latest=now by host index
| stats dc(host) as sources, dc(index) as indexes""",
            AREA_FLOW,
            "null()",
            'sources." sources into ".indexes." indexes (4h)"',
        ),
        _area_row(
            hec_state_core()
            + '\n| stats count as tokens, count(eval(hec_state="ALERT")) as alerts, count(eval(hec_state="YELLOW")) as watch',
            AREA_HEC,
            "case(tokens=0, null(), alerts>0, 0, watch>0, 1, 1=1, 2)",
            'if(tokens=0, "No HEC token metrics", tokens." active tokens, ".alerts." silent vs baseline")',
        ),
        _area_row(
            r"""
| tstats count as events where index=`exec_health_idx` `exec_health_syslog` earliest=-15m latest=now""",
            AREA_SC4S,
            "if(events>0, 2, null())",
            'events." syslog events in 15m"',
        ),
        # A keyword match can be message content rather than an outage, so it is YELLOW here.
        _area_row(
            Q_SC4S_ERRORS + "\n| stats count as n, sum(issues) as issues\n| fillnull value=0 issues",
            AREA_SC4S,
            "if(issues>0, 1, null())",
            'issues." syslog error or warning matches"',
        ),
        _area_row(
            Q_EDGE_QUEUE
            + "\n| stats count as processors, max(queue_fill_pct) as max_fill, sum(export_errors_per_sec) as errors\n| fillnull value=0 max_fill, errors",
            AREA_SC4S,
            "case(processors=0, null(), errors>0 OR max_fill>=80, 0, max_fill>=50, 1, 1=1, 2)",
            'if(processors=0, "No Edge Processor metrics", processors." Edge processors, queue ".max_fill."% full, ".errors." export errors/sec")',
        ),
        _area_row(
            Q_EDGE_SUMMARY,
            AREA_SC4S,
            "if(events_in_eps>0 AND events_out_eps=0, 0, null())",
            'if(events_in_eps>0, events_in_eps." events/sec into Edge, ".events_out_eps." out", null())',
        ),
    ]
    appended = "".join(f"\n| append [\n{row}\n]" for row in rows[1:])
    return (
        rows[0]
        + appended
        + r"""
| stats min(score) as _score, list(detail) as detail by area
| eval detail=mvjoin(detail, "; ")
| eval status=case(isnull(_score), "N/A", _score>=2, "GREEN", _score>=1, "YELLOW", 1=1, "RED")
| eval _color_rank=case(isnull(_score), 3, _score<1, 1, _score<2, 2, 1=1, 3)
| sort _color_rank, area
| table area, status, detail, _score, _color_rank"""
    )


EXEC_AGENT_COUNTS = r"""
| where status="open"
| stats count as open_findings, count(eval(severity="RED")) as red_findings
| eval health_score=case(red_findings>0, 0, open_findings>0, 1, 1=1, 2)
"""


# ---------------------------------------------------------------------------
# Host heartbeat
# ---------------------------------------------------------------------------

Q_PHONE_HOME = (liveness_head("host=$host_filter$") + r"""
| eval last_data_received=strftime(last_data, "%Y-%m-%d %H:%M:%S")
| eval last_internal_heartbeat=strftime(last_heartbeat, "%Y-%m-%d %H:%M:%S")
| eval data_age=tostring(data_age_sec, "duration"), heartbeat_age=tostring(heartbeat_age_sec, "duration")
""" + LIVENESS_STATE + r"""
| eval _color_rank=case(state="HOST DOWN" OR state="DATA SILENT" OR state="HEARTBEAT ONLY", 1, state="DELAYED", 2, 1=1, 3)
| eval _heartbeat_sec=heartbeat_age_sec, _data_sec=data_age_sec
| table host, last_data_received, last_internal_heartbeat, data_age, heartbeat_age, state, _heartbeat_sec, _data_sec, _color_rank
| sort _color_rank, host
""").strip()

def host_state_counts(clause: str) -> str:
    """Hosts per liveness state. Shared with the executive rollup so they agree."""
    return (
        liveness_head(clause) + "\n" + LIVENESS_STATE + "\n| stats count as hosts by state"
    )


Q_STATE_COUNTS = host_state_counts("host=$host_filter$")

HEARTBEAT_VIEW = r"""
| eval usual_gap=tostring(typical_gap, "duration"), current=tostring(current_gap, "duration"), bound=if(isnotnull(bound_sec), tostring(bound_sec, "duration"), "n/a")
| eval _color_rank=case(heartbeat_band="QUIET", 1, heartbeat_band="LEARNING", 2, 1=1, 3)
| eval _usual_sec=typical_gap, _current_sec=current_gap, _bound_sec=bound_sec
| table host, usual_gap, current, bound, samples, heartbeat_band, _usual_sec, _current_sec, _bound_sec, _color_rank
| sort _color_rank, host
"""

HOST_SEASON_VIEW = r"""
| eval _color_rank=case(season_state="BELOW", 1, season_state="LEARNING", 2, 1=1, 3)
| table host, hour, events, typical, lower, samples, season_state, _color_rank
| sort _color_rank, host
"""

Q_HEARTBEAT_LEARNED = heartbeat_learned_core("host=$host_filter$") + HEARTBEAT_VIEW

# One row per host for the heartbeat strips on Host Heartbeat: how many _internal events
# the host sent in each 15-minute bucket over the last 24 hours, for the 12 hosts that have
# been quiet longest. The page draws a cell per bucket: none is a gap, far below the host's
# own median is a low heartbeat, anything else is a normal one.
Q_HEARTBEAT_STRIPS = r"""
| tstats count where index=_internal host=$host_filter$ earliest=-24h@m latest=now by host _time span=15m
| sort 0 host _time
| stats list(_time) as beat_times, list(count) as beat_counts, min(_time) as first_beat, max(_time) as last_beat, median(count) as typical_count, count as buckets by host
| eval age_sec=round(now()-last_beat, 0)
| sort 0 -age_sec
| head 12
| table host, first_beat, last_beat, age_sec, typical_count, buckets, beat_times, beat_counts
""".strip()

Q_HOST_SEASON = season_core("host", "host=$host_filter$") + HOST_SEASON_VIEW

Q_INDEX_SEASON = season_core("index") + r"""
| eval _color_rank=case(season_state="BELOW", 1, season_state="LEARNING", 2, 1=1, 3)
| table index, hour, events, typical, lower, samples, season_state, _color_rank
| sort _color_rank, index
"""

Q_HEALTH_FEATURES = (
    Q_HEALTH_BY_FEATURE
    + "\n"
    + r"""| eval status=case(score>=2, "GREEN", score>=1, "YELLOW", 1=1, "RED")
| eval _color_rank=case(score<=0, 1, score<2, 2, 1=1, 3)
| table feature, status, unhealthy_hosts, _color_rank
| sort _color_rank, feature
""".strip()
)

# tstats per host per event-time minute instead of reading every raw event. The
# lag of a minute is its newest index time minus the middle of that minute, so
# each figure is within about 30 seconds of the per-event value. The clock-ahead
# test uses the oldest index time against the end of the minute, so it never
# fires on rounding alone.
Q_LATENCY = r"""
| tstats count as events, min(_indextime) as first_indexed, max(_indextime) as last_indexed where index=`exec_health_idx` host=$host_filter$ earliest=-15m@m latest=now by host _time span=1m
| eval lag=last_indexed-(_time+30), early=first_indexed-(_time+60)
| stats sum(events) as events, avg(lag) as avg_lag, perc95(lag) as p95_lag, max(lag) as max_lag, min(early) as min_lag by host
| eval avg_lag_sec=round(avg_lag, 1), p95_lag_sec=round(p95_lag, 1), max_lag_sec=round(max_lag, 1)
| eval latency_state=case(
    min_lag < -300, "CLOCK AHEAD",
    p95_lag > 3*`exec_health_latency_sec`, "HIGH",
    p95_lag > `exec_health_latency_sec`, "DELAYED",
    1=1, "OK")
| eval _color_rank=case(latency_state="HIGH" OR latency_state="CLOCK AHEAD", 1, latency_state="DELAYED", 2, 1=1, 3)
| table host, events, avg_lag_sec, p95_lag_sec, max_lag_sec, latency_state, _color_rank
| sort _color_rank, -p95_lag_sec
""".strip()

BASELINE_VIEW = r"""
| eval current_eps=round(events/900, 2), baseline_eps=round(mean_vol/900, 2)
| eval _color_rank=case(baseline_state="ALERT", 1, baseline_state="WARMUP", 2, 1=1, 3)
| table host, events, mean_vol, stdev_vol, lower_bound, current_eps, baseline_eps, z_score, baseline_state, _color_rank
| sort _color_rank, host
"""

Q_BASELINE_ALL = host_baseline_core("host=$host_filter$") + BASELINE_VIEW


# ---------------------------------------------------------------------------
# HEC
# ---------------------------------------------------------------------------

def hec_state_core() -> str:
    """Per-token baseline vs recent window, zero-filled.

    Token metrics are written once per metrics_report_interval (60s) and only while
    a token is active, so a silent token has no rows at all: timechart + fillnull
    turns that absence into zeros. The window ends one minute back to absorb
    indexing lag. "recent" is the last N complete minutes; "baseline" is the
    60 minutes before that, reported as events per second.
    Shared by the dashboard and savedsearches.conf.
    """
    return r"""
search `exec_health_hec_metrics` earliest=-2h@m latest=-1m@m
| `exec_health_hec_normalize`
| timechart span=1m limit=0 useother=f sum(hec_events) as events by token
| fillnull value=0
| untable _time token events
| eval minutes_ago=round((relative_time(now(), "-1m@m")-_time)/60, 0)
| eval window=case(minutes_ago>=1 AND minutes_ago<=`exec_health_hec_silence_min`, "recent", minutes_ago>`exec_health_hec_silence_min` AND minutes_ago<=`exec_health_hec_silence_min`+60, "baseline")
| stats sum(eval(if(window="recent", events, 0))) as recent_events, sum(eval(if(window="baseline", events, 0))) as baseline_events, count(eval(window="recent" AND events=0)) as silent_minutes by token
| eval baseline_eps=round(baseline_events/3600, 2), recent_eps=round(recent_events/(60*`exec_health_hec_silence_min`), 2)
| lookup hec_token_map token OUTPUT token_name, owner
| eval token_label=coalesce(token_name, token), owner=coalesce(owner, "unmapped")
| eval hec_state=case(
    baseline_eps >= `exec_health_hec_baseline_eps` AND recent_events=0, "ALERT",
    baseline_eps >= 10 AND recent_events=0, "YELLOW",
    1=1, "OK")
""".strip()


Q_HEC_TIMECHART = r"""
search `exec_health_hec_metrics`
| `exec_health_hec_normalize`
| lookup hec_token_map token OUTPUT token_name
| eval token_label=coalesce(token_name, token)
| timechart span=5m sum(hec_events) as events by token_label
""".strip()

Q_HEC_STATE = hec_state_core() + r"""
| eval _color_rank=case(hec_state="ALERT", 1, hec_state="YELLOW", 2, 1=1, 3)
| table token, token_label, owner, recent_events, recent_eps, baseline_eps, silent_minutes, hec_state, _color_rank
| sort _color_rank, token_label
"""

# A decision closes a problem for 24 hours. A problem still firing after that is open
# again and needs a new decision, which resets the clock. The findings search only
# returns problems firing now, so this never reopens one that has gone away.
DECISION_STATUS = r"""
| lookup dq_agent_approvals finding_id OUTPUT decision AS rec_decision, decided_at AS rec_decided_at
| eval reopened=if(isnotnull(rec_decision) AND now()-strptime(rec_decided_at, "%Y-%m-%d %H:%M:%S")>=86400, 1, 0)
| eval status=case(reopened=1, "open", rec_decision="approve", "approved", rec_decision="dismiss", "dismissed", 1=1, "open")
""".rstrip()

# The click that records a decision also updates the page at once. Without this the
# queue and the write run side by side and the queue can read the lookup before the
# write lands. Only the clicked row is overridden, and only for an open row; after the
# next click the lookup (already written) is the source again.
DECISION_NOW = r"""
| eval _now_status=case(
    "$tok_row_status$"!="open" OR finding_id!="$tok_finding_id$", null(),
    "$tok_cell$"="approve", "approved",
    "$tok_cell$"="dismiss", "dismissed")
| eval status=coalesce(_now_status, status)
| fields - _now_status
""".rstrip()

Q_DQ_AGENT_FINDINGS = dq_agent_findings_core() + r"""
| eval finding_id=sha256(issue."|".entity)
| lookup dq_agent_playbooks fix_type OUTPUT playbook_name, likely_cause, confidence, tool_plan, splunk_web_path
""".rstrip() + DECISION_STATUS + r"""
| eval action=if(status="open", "Review", "Resolved")
| eval agent_thought="OBSERVE: "+issue+" on "+entity+". INVESTIGATE: "+coalesce(tool_plan, "learned baselines")+". TOOLS: fwdType="+coalesce(tool_fwdType, "n/a")+" conn="+coalesce(tool_conn, "n/a")+" err_component="+coalesce(tool_err_component, "none")+" err_count="+coalesce(tostring(tool_err_count), "0")+". HYPOTHESIZE: "+coalesce(likely_cause, "needs human review")+" (confidence "+coalesce(confidence, "n/a")+"). PROPOSE: "+suggested_fix+". ACT: wait for human APPROVE or DISMISS — never change Splunk unattended."
| lookup dq_agent_config_samples fix_type OUTPUT sample AS cfg_sample, check_command AS cfg_cmd, check_search AS cfg_search
| eval safe_entity=replace(coalesce(entity, "none"), "[^A-Za-z0-9._:/ -]", "_")
| eval cfg_sample=replace(coalesce(cfg_sample, "none"), "\{\{entity\}\}", safe_entity), cfg_cmd=replace(coalesce(cfg_cmd, "none"), "\{\{entity\}\}", safe_entity), cfg_search=replace(coalesce(cfg_search, "none"), "\{\{entity\}\}", safe_entity)
| eval cfg_sample=substr(replace(replace(replace(replace(coalesce(cfg_sample, "none"), "@@", " ; "), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 700)
| eval cfg_cmd=substr(replace(replace(replace(coalesce(cfg_cmd, "none"), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 300)
| eval cfg_search=substr(replace(replace(replace(coalesce(cfg_search, "none"), "\|", " [pipe] "), "`", " "), "\$", " "), 1, 500)
""" + "\n| eval cfg_sample=replace(cfg_sample, \"\\\"\", \" \")\n| eval cfg_cmd=replace(cfg_cmd, \"\\\"\", \" \")\n| eval cfg_search=replace(cfg_search, \"\\\"\", \" \")\n" + r"""
| eval ai_brief="Role: Splunk IQ Health Agent. Goal: diagnose Splunk infrastructure health (instance features, ingestion, silent hosts, search CPU, HEC, SC4S, Edge) and propose fixes. Hard constraint: do not apply changes; a human must approve. Issue: "+coalesce(issue, "unknown")+". Entity: "+coalesce(entity, "unknown")+". Evidence: "+coalesce(evidence, "none")+". Forwarder type: "+coalesce(tool_fwdType, "unknown")+". Connection: "+coalesce(tool_conn, "unknown")+". Recent _internal errors: "+coalesce(tostring(tool_err_count), "0")+" ("+coalesce(tool_err_component, "none")+"). Playbook: "+coalesce(playbook_name, "none")+". Likely cause: "+coalesce(likely_cause, "unknown")+". Suggested fix: "+coalesce(suggested_fix, "none")+". Splunk Web: "+coalesce(splunk_web_path, "n/a")+". Sample config to validate: "+cfg_sample+". Host check to validate: "+cfg_cmd+". Splunk check to validate: "+cfg_search+". In the sample and the checks, [pipe] stands for the pipe character. Reply in under 400 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use the headings the answer needs, including a root cause, a confidence, and numbered admin steps. Then validate the sample config and both checks: say whether each would confirm this issue and is safe to hand to an admin. End with exactly three lines and nothing after them. SAMPLE_CHECK: pass or fail, then a short reason. FIX_CHECK: pass or fail, then a short reason. SUPPORT_TICKET: yes or no, then a short reason. Use SUPPORT_TICKET yes only when the next step is to open a Splunk support ticket. Do not request secrets or HEC token values."
| eval ai_brief=replace(replace(replace(replace(ai_brief, "\|", " [pipe] "), "`", " "), "\$", " "), "[\r\n]+", " ")
""" + "\n| eval ai_brief=replace(ai_brief, \"\\\"\", \" \")\n| eval ai_brief=substr(ai_brief, 1, 5800)\n" + r"""
| eval _color_rank=case(status!="open", 3, severity="RED", 1, severity="YELLOW", 2, 1=1, 3)
| table finding_id, severity, issue, entity, evidence, suggested_fix, fix_type, proposed_config, playbook_name, likely_cause, confidence, tool_plan, splunk_web_path, tool_fwdType, tool_conn, tool_err_component, tool_err_count, agent_thought, ai_brief, status, action, _color_rank
| sort _color_rank, issue, entity
"""

Q_HEC_TOTALS = r"""
search `exec_health_hec_metrics`
| `exec_health_hec_normalize`
| stats sum(hec_events) as events, dc(token) as tokens, sum(hec_bytes) as bytes
| fillnull value=0 events, tokens, bytes
| eval events_per_sec=round(events/14400, 1)
| eval gb=round(bytes/1024/1024/1024, 3)
""".strip()

# Failed requests log "token name=<input name>, channel=..., reply=<code>".
Q_HEC_HANDLER = r"""
search `exec_health_hec_handler`
| rex "token name=(?<token>[^,]+)"
| rex "reply=(?<reply>\d+)"
| eval token=coalesce(token, "n/a")
| eval is_error=if(log_level="ERROR" OR log_level="WARN", 1, 0)
| stats count as events, sum(is_error) as errors, values(reply) as reply_codes by token
| lookup hec_token_map token OUTPUT token_name, owner
| eval token_label=coalesce(token_name, token)
| eval _color_rank=if(errors>0, 1, 3)
| table token, token_label, owner, events, errors, reply_codes, _color_rank
| sort 0 -errors, -events
""".strip()

Q_HEC_ERRORS = r"""
search `exec_health_hec_handler` (log_level=ERROR OR log_level=WARN)
| timechart span=5m count as handler_issues
""".strip()

# HttpInputDataHandler lines look like:
# Failed processing http input, token name=<input name>, source_IP=<client>,
# reply=<n>, status_message="...", parsing_err="invalid_index='<index>'"
# token name is the HEC input name, never the token secret.
Q_HEC_PARSE = r"""
search `exec_health_hec_handler`
| rex field=_raw "token name=(?<token>[^,\s]+)"
| rex field=_raw "source_IP=(?<source_ip>[^,\s\"]+)"
| rex field=_raw "forwarded_source_IP=\"?(?<forwarded_ip>[^,\"\s]+)"
| rex field=_raw "reply=(?<reply>\d+)"
| rex field=_raw "events_processed=(?<events_processed>\d+)"
| rex field=_raw "status_message=\"(?<status_message>[^\"]*)\""
| rex field=_raw "invalid_index='(?<bad_index>[^']+)'"
| rex field=_raw "invalid_sourcetype='(?<bad_sourcetype>[^']+)'"
| rex field=_raw "sourcetype=(?<logged_sourcetype>[^,\s\"]+)"
| rex field=_raw "\bsource=(?<logged_source>[^,\s\"]+)"
| rex field=_raw "\bindex=(?<logged_index>[^,\s\"]+)"
| eval token=coalesce(token, "n/a")
| eval data_source=coalesce(forwarded_ip, source_ip, "not logged")
| eval splunk_index=coalesce(bad_index, logged_index, "not logged")
| eval sourcetype=coalesce(bad_sourcetype, logged_sourcetype, "not logged")
| eval hec_source=coalesce(logged_source, "not logged")
| eval events_processed=coalesce(events_processed, 0)
| eval reply_label=case(
    reply="0", "Success",
    reply="1", "Token disabled",
    reply="2", "Token is required",
    reply="3", "Invalid authorization",
    reply="4", "Invalid token",
    reply="5", "No data",
    reply="6", "Invalid data format",
    reply="7", "Incorrect index",
    reply="9", "Server is busy",
    reply="10", "Data channel is missing",
    reply="11", "Invalid data channel",
    reply="12", "Event field is required",
    reply="13", "Event field cannot be blank",
    reply="14", "ACK is disabled",
    reply="15", "Error in handling indexed fields",
    reply="16", "Query string authorization is not enabled",
    isnotnull(reply), "reply ".reply,
    1=1, "n/a")
| lookup hec_token_map token OUTPUT token_name
| eval token_label=coalesce(token_name, token)
""".strip()

Q_HEC_INPUT_ERRORS = (Q_HEC_PARSE + r"""
| where log_level="ERROR" OR log_level="WARN" OR (isnotnull(reply) AND reply!="0")
| stats count as errors, sum(events_processed) as events_processed, latest(status_message) as status_message by data_source, token_label, splunk_index, sourcetype, hec_source, reply_label
| eval _color_rank=1
| sort 0 -errors
| table data_source, token_label, splunk_index, sourcetype, hec_source, reply_label, errors, events_processed, status_message, _color_rank
""").strip()

Q_HEC_FLOW = (Q_HEC_PARSE + r"""
| where token!="n/a" OR data_source!="not logged"
| stats sum(events_processed) as events, count as requests, sum(eval(if(log_level="ERROR" OR log_level="WARN" OR (isnotnull(reply) AND reply!="0"), 1, 0))) as errors by data_source, token_label, splunk_index, sourcetype
| eval flow_index=if(splunk_index="not logged" AND sourcetype="not logged", "not logged", splunk_index." · ".sourcetype)
| eval _color_rank=if(errors>0, 1, 3)
| sort 0 -events, -errors
| head 80
| table data_source, token_label, splunk_index, sourcetype, flow_index, events, requests, errors, _color_rank
""").strip()


# ---------------------------------------------------------------------------
# SC4S + Edge / Ingest Processor
# ---------------------------------------------------------------------------

Q_SC4S_TIME = r"""
| tstats count as events where index=`exec_health_idx` `exec_health_syslog` by _time span=5m sourcetype
| timechart span=5m sum(events) as events by sourcetype
""".strip()

Q_SC4S_HOSTS = r"""
| tstats count as events where index=`exec_health_idx` `exec_health_syslog` by host sourcetype
| sort 0 -events
| head 50
| eval _color_rank=3
""".strip()

# Data source against ingestion path. Every event whose sourcetype or source looks like
# syslog or SC4S is grouped by host and sourcetype and given the same ingestion path that
# Data Topology shows. A source that is a file path or a Windows log can only have been read
# by a forwarder or a local file input, so it is never a syslog message, whatever its
# sourcetype says. The rest is judged by the path: SC4S or a syslog port is syslog, HEC or
# Edge Processor is how SC4S and Edge deliver, and a forwarder (UF, HF) is not syslog.
Q_SC4S_PATHS = (
    "| tstats count as events where index=`exec_health_idx` `exec_health_sc4s` by host sourcetype source index\n"
    + Q_TOPO_ENRICH
    + "\n"
    + Q_TOPO_CLASSIFY
    + r"""
| stats sum(events) as events, first(source) as source by host, sourcetype, ingest_method, file_src
| eval syslog_path=case(
    file_src=1, "NOT SYSLOG",
    ingest_method="SC4S" OR ingest_method="Syslog", "SYSLOG",
    ingest_method="HEC" OR ingest_method="Edge Processor", "HEC OR EDGE",
    ingest_method="UF" OR ingest_method="UF (inferred)" OR ingest_method="HF" OR ingest_method="Local input", "NOT SYSLOG",
    1=1, "UNCLEAR")
| eval _color_rank=case(syslog_path="NOT SYSLOG", 1, syslog_path="UNCLEAR", 2, 1=1, 3)
| sort 0 _color_rank, -events
| head 300
| table host, sourcetype, source, ingest_method, events, syslog_path, _color_rank
""".rstrip()
)

Q_SC4S_ERRORS = ("search " + sc4s_scope() + r""" `exec_health_sc4s` (error OR warn OR fail OR "connection refused" OR hang OR dropped)
| stats count as issues by host, sourcetype
| eval _color_rank=if(issues>0, 1, 3)
| sort 0 -issues
""").strip()

Q_EDGE_THROUGHPUT = r"""
| mstats rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps, rate_sum(processor_bytes_in_total) as bytes_in_eps, rate_sum(processor_bytes_out_total) as bytes_out_eps where `exec_health_edge_mstats` by host span=5m
| eval filter_efficiency_pct=if(events_in_eps>0, round(((events_in_eps-events_out_eps)/events_in_eps)*100, 2), 0)
| eval dropped_or_filtered_eps=round(events_in_eps-events_out_eps, 2)
| eval events_in_eps=round(events_in_eps, 2), events_out_eps=round(events_out_eps, 2)
| eval _color_rank=case(events_in_eps>0 AND events_out_eps=0, 1, filter_efficiency_pct>50, 2, 1=1, 3)
""".strip()

Q_EDGE_SUMMARY = r"""
| mstats rate_sum(processor_events_in_total) as events_in_eps, rate_sum(processor_events_out_total) as events_out_eps, rate_sum(processor_bytes_in_total) as bytes_in_eps, rate_sum(processor_bytes_out_total) as bytes_out_eps where `exec_health_edge_mstats`
| appendpipe [ stats count | where count=0 | eval events_in_eps=0, events_out_eps=0, bytes_in_eps=0, bytes_out_eps=0 ]
| fillnull value=0 events_in_eps, events_out_eps, bytes_in_eps, bytes_out_eps
| eval filter_efficiency_pct=if(events_in_eps>0, round(((events_in_eps-events_out_eps)/events_in_eps)*100, 2), 0)
| eval events_in_eps=round(events_in_eps, 2), events_out_eps=round(events_out_eps, 2)
| eval bytes_in_mbps=round(bytes_in_eps/1024/1024, 3)
""".strip()

Q_EDGE_QUEUE = r"""
| mstats max(queue_size_bytes) as queue_size_bytes, max(queue_max_bytes) as queue_max_bytes, rate_sum(export_destination_errors_total) as export_errors_per_sec where `exec_health_edge_mstats` by host
| eval queue_mb=round(queue_size_bytes/1024/1024, 2)
| eval queue_fill_pct=if(queue_max_bytes>0, round(queue_size_bytes/queue_max_bytes*100, 1), null())
| eval export_errors_per_sec=round(coalesce(export_errors_per_sec, 0), 3)
| eval _color_rank=case(export_errors_per_sec>0 OR queue_fill_pct>=80, 1, queue_fill_pct>=50, 2, 1=1, 3)
| table host, queue_mb, queue_fill_pct, export_errors_per_sec, _color_rank
""".strip()

Q_EDGE_LOGS = r"""
search index=_internal (source="*edge.log" OR sourcetype=edge OR sourcetype=*edge*processor* OR component=IngestActions OR component=IngestProcessor)
| eval is_drop=if(match(_raw, "(?i)drop|filter|sending_queue is full"), 1, 0)
| stats count as events, sum(is_drop) as drop_mentions by sourcetype, host
| eval _color_rank=if(drop_mentions>0, 1, 3)
| sort 0 -drop_mentions, -events
""".strip()

Q_INDEXED_COMPARE = r"""
| tstats count as indexed_events where index=`exec_health_idx` by _time span=5m
| timechart span=5m sum(indexed_events) as indexed_events
""".strip()

Q_INGEST_ACTIONS = r"""
search index=_internal sourcetype=splunkd source=*metrics.log group=queue blocked=true
| timechart span=5m limit=10 count as blocked_reports by name
""".strip()


# Only writes when APPROVE/DISMISS is chosen. Empty results skip appendpipe, so
# page load does not rewrite the lookup (that long job was getting cancelled).
Q_DQ_SAVE_DECISION = r"""
| makeresults
| eval finding_id="$tok_finding_id$", cell="$tok_cell$", row_status="$tok_row_status$"
| eval decision=case(cell="approve" OR cell="dismiss", cell)
| where isnotnull(decision) AND row_status="open" AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder"
| eval actor="human_dashboard", decided_at=strftime(now(), "%Y-%m-%d %H:%M:%S"), note="human_in_the_loop", entity="none"
| eval _key=finding_id
| table _key, finding_id, decision, actor, decided_at, note, entity
| appendpipe [
    | outputlookup append=true dq_agent_approvals
]
| where finding_id="$tok_finding_id$"
| eval _color_rank=if(decision="approve" OR decision="dismiss", 3, 2)
| table decided_at, finding_id, decision, actor, _color_rank
"""

Q_DQ_RECORDED_READ = r"""
| inputlookup dq_agent_approvals
| eval _gate="$tok_cell$|$tok_row_status$"
| where finding_id="$tok_finding_id$" AND "$tok_finding_id$"!="none" AND finding_id!="placeholder"
| eval decision_state=if(now()-strptime(decided_at, "%Y-%m-%d %H:%M:%S")>=86400, "reopened: needs a new decision", "current")
| eval _color_rank=case(decision_state!="current", 2, decision="approve" OR decision="dismiss", 3, 1=1, 2)
| table decided_at, finding_id, decision, decision_state, actor, _color_rank
"""

Q_DQ_AGENT_ASK = r"""
| eval q=lower("$tok_ask$")
| eval q=replace(q, "[^a-z0-9 ]", "")
| where q="all" OR q="" OR like(lower(issue." ".entity." ".coalesce(likely_cause, "")." ".suggested_fix." ".coalesce(fix_type, "")), "%".q."%")
"""

# A problem is RECURRING when an AI suggestion for the same finding_id (issue + entity)
# was saved at least 24 hours ago. Same-day retries of one incident do not count.
RECUR_HISTORY = r"""
| join type=left finding_id [
    | inputlookup dq_agent_ai_suggestions
    | where now()-strptime(suggested_at, "%Y-%m-%d %H:%M:%S")>=86400
    | sort 0 -suggested_at
    | stats first(suggestion) AS previous_suggestion, first(suggested_at) AS previous_at, last(suggested_at) AS first_suggested_at, count AS earlier_suggestions by finding_id
]
| eval recurring=if(isnotnull(first_suggested_at), "RECURRING", "no")
""".rstrip()

Q_DQ_QUEUE_VIEW = r"""
| eval _gate="$tok_cell$|$tok_row_status$"
""" .rstrip() + RECUR_HISTORY + r"""
""".rstrip() + DECISION_STATUS + DECISION_NOW + r"""
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval approve=if(status="open", "Approve", "—"), dismiss=if(status="open", "Dismiss", "—")
| eval _color_rank=case(status!="open", 3, severity="RED", 1, severity="YELLOW", 2, 1=1, 3)
| eval fix=coalesce(suggested_fix, "")
| eval fix=if(len(fix)>80, substr(fix,1,80)."...", fix)
| eval _finding_id=finding_id, _ai_brief=ai_brief, _ai_auto="ask"
| eventstats count(eval(status="open")) as issues, count(eval(status="open" AND severity="RED")) as red_issues
| eval agent_status=case(red_issues>0, "RED", issues>0, "YELLOW", 1=1, "GREEN")
| eval where_to_act=coalesce(splunk_web_path, "Open the matching dashboard in this app")
| table severity, issue, entity, fix, recurring, confidence, status, approve, dismiss, likely_cause, suggested_fix, where_to_act, evidence, playbook_name, fix_type, agent_status, issues, _finding_id, _ai_brief, _ai_auto, _color_rank
"""


# The HTML page's sample: a lookup read only. The page already has the row's
# fix_type and entity, so it does not rerun the findings search.
Q_DQ_SAMPLE_LOOKUP = r"""
| inputlookup dq_agent_config_samples where fix_type="$tok_fix_type$"
| eval entity="$tok_entity$"
| eval safe_entity=replace(entity, "[^A-Za-z0-9._:/ -]", "_")
| eval rows="File|".conf_file."@@Goes in|".where_it_goes."@@Splunk Cloud|".cloud_note."@@Sample|".replace(sample, "@@", "@@Sample|")."@@Check on the host|".check_command."@@Check in Splunk|".check_search
| eval rows=split(replace(rows, "\{\{entity\}\}", safe_entity), "@@")
| mvexpand rows
| rex field=rows "^(?<part>[^|]*)\|(?<text>.*)"
| where text!="none"
| table part, text
| appendpipe [
    | stats count
    | where count=0
    | eval part="Sample", text="Select a row in the work queue to see a sample config for that problem."
    | fields - count
]
| eval _color_rank=3
"""


# AI provider SPL shared by every search that reads the saved config or calls splunkiqai.
# The saved KV row wins; until the UI saves one, the exec_health_ai_* macros apply.
AI_CFG_LOOKUP = r"""| lookup dq_agent_ai_config stanza OUTPUT mode, provider, model, endpoint, api_key, updated_at"""
AI_CFG_DEFAULTS = r"""| eval _updated=coalesce(tostring(updated_at), "0")
| eval used_ui=if(_updated="0" OR _updated="", 0, 1)
| eval mode=if(used_ui=0, "`exec_health_ai_mode`", coalesce(mode, "off"))
| eval provider=if(used_ui=0, "`exec_health_ai_provider`", coalesce(provider, "none"))
| eval model=if(used_ui=0, "`exec_health_ai_model`", coalesce(model, "none"))
| eval endpoint=if(used_ui=0, "`exec_health_ai_endpoint`", coalesce(endpoint, "none"))"""
AI_KEY_OK = r"""| eval key_ok=if(isnotnull(api_key) AND api_key!="" AND api_key!="none", 1, 0)"""
AI_ANTHROPIC_FIX = r"""| eval endpoint=if(provider="anthropic" AND NOT match(lower(coalesce(endpoint, "")), "anthropic"), "https://api.anthropic.com/v1/messages", endpoint)
| eval model=if(provider="anthropic" AND (NOT match(lower(coalesce(model, "")), "^claude") OR lower(coalesce(model, ""))="claude-opus-4" OR match(lower(coalesce(model, "")), "^claude-3-")), "claude-haiku-5-5", model)"""
AI_PROVIDER_LOOKUP = r"""| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=if(endpoint="none" OR isnull(endpoint) OR endpoint="", coalesce(default_endpoint, "none"), endpoint)"""
AI_SAVE_LATCH = r"""| eval save="$tok_cfg_save$"
| eval key_len=tonumber(mvindex(split(save, "|"), 3))
| eval want="save|".replace(lower("$tok_cfg_provider$"), "[^a-z]", "")."|".replace("$tok_cfg_model$", "[^A-Za-z0-9._-]", "")."|".tostring(key_len)"""
AI_FORM_CHOICE = r"""| eval provider=replace(lower("$tok_cfg_provider$"), "[^a-z]", "")
| eval provider=if(provider="openai" OR provider="cisco" OR provider="azure" OR provider="anthropic" OR provider="custom", provider, "none")
| eval model=replace("$tok_cfg_model$", "[^A-Za-z0-9._-]", "")
| eval model=if(model="" OR isnull(model), "none", model)"""
AI_SETUP_FLAGS = r"""| eval key_state=if(isnotnull(api_key) AND api_key!="" AND api_key!="none", "SET", "MISSING")
| eval model_ok=if(isnotnull(model) AND model!="" AND model!="none", 1, 0)
| eval endpoint_ok=if(isnotnull(endpoint) AND endpoint!="" AND endpoint!="none", 1, 0)"""
AI_SETUP_STATE = r"""| eval setup_reason=case(
    mode!="provider" OR provider="none" OR provider="", "Local only. No provider is saved.",
    key_state!="SET", "Setup incomplete: API key is missing. Enter a key and click SAVE.",
    model_ok=0, "Setup incomplete: model is missing. Enter a model id and click SAVE.",
    endpoint_ok=0, "Setup incomplete: ".coalesce(provider_label, provider)." has no endpoint. Set default_endpoint in the provider catalog, then SAVE again.",
    1=1, "Ready. Provider ".coalesce(provider_label, provider).", model ".model.", key SET.")
| eval ai_status=case(
    mode!="provider" OR provider="none" OR provider="", "LOCAL",
    key_state="SET" AND model_ok=1 AND endpoint_ok=1, "READY",
    1=1, "FAILED")"""
AI_TEXT_REPLY = r"""| eval status=if(ai_result="replied", "replied", "failed")
| eval reply=if(ai_result="replied", ai_reply, "none")
| eval cleanup_error=if(ai_result="replied", "none", coalesce(ai_error, "no reply"))
| fields - api_key
| eval _color_rank=if(status="replied", 3, 1)
| table status, reply, cleanup_error, provider, model, _color_rank"""
AI_CFG_RESOLVE = "\n".join((AI_CFG_LOOKUP, AI_CFG_DEFAULTS, AI_KEY_OK))
AI_PROVIDER_ENDPOINT = "\n".join((AI_PROVIDER_LOOKUP, AI_ANTHROPIC_FIX))


def ai_text_ask(brief: str) -> str:
    """Click-only AI ask on $tok_ai_brief$ facts. The reply goes back to the page; nothing is stored."""
    return "\n".join((
        "| makeresults",
        '| eval facts="$tok_ai_brief$", stanza="default"',
        AI_CFG_RESOLVE,
        '| where mode="provider" AND provider!="none" AND provider!="" AND key_ok=1 AND len(coalesce(facts, ""))>40',
        AI_PROVIDER_ENDPOINT,
        "| eval ai_brief=" + brief,
        "| eval is_ping=0",
        "| splunkiqai",
        AI_TEXT_REPLY,
    ))

Q_DQ_AI_CFG_ROW = (r"""
| makeresults
| eval stanza="default", mode="off", provider="none", model="none", endpoint="none", api_key="none", inbox_index="_internal", inbox_sourcetype="splunk_iq_ai_unconfigured", updated_by="system", updated_at="0", note="seed", _seed=1
| inputlookup append=true dq_agent_ai_config
| eval stanza=coalesce(stanza, "default")
| eval _seed=coalesce(_seed, 0)
""" + AI_KEY_OK + r"""
| eval rank=case(key_ok=1, 3, _seed=0, 2, 1=1, 1)
| sort 0 -rank
| dedup stanza
| where stanza="default"
| head 1
""" + AI_CFG_DEFAULTS + r"""
| eval inbox_index=coalesce(inbox_index, "_internal")
| eval inbox_sourcetype=coalesce(inbox_sourcetype, "splunk_iq_ai_unconfigured")
""").strip()


# Writes a pending ASK row only after the ASK tile is clicked. Page load is a no-op.
# Each reply is also appended to dq_agent_ai_suggestions (KV Store), which keeps every
# reply and survives app updates. dq_agent_ai_requests keeps only the latest per finding.
Q_DQ_AI_ASK_WRITE = r"""
| makeresults
| eval ask="$tok_ai_ask$", cell="$tok_cell$", finding_id="$tok_finding_id$", entity="$tok_entity$", issue="$tok_issue$", ai_brief="$tok_ai_brief$", stanza="default"
""" + AI_CFG_RESOLVE + r"""
| where match(ask, "^(ask|retry)") AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder" AND mode="provider" AND provider!="none" AND provider!="" AND key_ok=1
| lookup dq_agent_ai_requests finding_id OUTPUT status AS prev_status, requested_at AS prev_at
| eval prev_age=coalesce(now()-strptime(coalesce(tostring(prev_at), ""), "%Y-%m-%d %H:%M:%S"), 99999)
| where NOT (prev_status="replied" AND prev_age<3600 AND cell!="fix")
""" + AI_PROVIDER_ENDPOINT + r"""
| eval actor="human_dashboard", requested_at=strftime(now(), "%Y-%m-%d %H:%M:%S")
| eval entity=if(entity="" OR isnull(entity), "none", entity)
| eval issue=if(issue="" OR isnull(issue), "none", issue)
| eval ai_brief=if(isnull(ai_brief) OR len(ai_brief)<60, "Role: Splunk IQ Health Agent. Diagnose this Splunk health finding and propose a fix. A human must approve any change. Issue: ".issue.". Entity: ".entity.". Reply in under 400 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and include a root cause, a confidence, and numbered admin steps. Then end with exactly three lines and nothing after them. SAMPLE_CHECK: pass or fail, then a short reason. FIX_CHECK: pass or fail, then a short reason. SUPPORT_TICKET: yes or no, then a short reason. Do not request secrets or HEC token values.", ai_brief)
""".rstrip() + RECUR_HISTORY + r"""
| eval ai_brief=if(recurring="RECURRING", ai_brief." This problem is recurring. An AI suggestion for it was first saved at ".coalesce(first_suggested_at, "an earlier date").". Most recent earlier suggestion, from ".coalesce(previous_at, "an earlier date").": ".substr(coalesce(previous_suggestion, "none"), 1, 1500)." Say why that fix may not have held and what to do differently.", ai_brief)
""".rstrip() + DECISION_STATUS + r"""
| eval ai_brief=if(reopened=1, ai_brief." A person recorded the decision ".coalesce(rec_decision, "none")." on this problem at ".coalesce(rec_decided_at, "an earlier date")." and it is still happening.", ai_brief)
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval is_ping=0
| splunkiqai
| eval status=if(ai_result="replied", "replied", "failed")
| eval note=if(ai_result="replied", "ask_ai_provider", "ask failed".if(coalesce(ai_http, "")!="", " (HTTP ".ai_http.")", "").": ".if(coalesce(ai_error, "")="", "no reply", ai_error))
| eval reply=if(ai_result="replied", ai_reply, "none")
| table finding_id, entity, issue, provider, model, endpoint, status, actor, requested_at, note, ai_brief, reply, recurring, first_suggested_at, earlier_suggestions, previous_suggestion
| appendpipe [
    | where status="replied"
    | eval suggested_at=requested_at, suggestion=reply
    | table suggested_at, finding_id, entity, issue, provider, model, actor, suggestion, recurring, first_suggested_at, earlier_suggestions, previous_suggestion
    | outputlookup append=true override_if_empty=false dq_agent_ai_suggestions
    | where 1=0
]
| appendpipe [
    | inputlookup append=true dq_agent_ai_requests
    | stats latest(entity) as entity, latest(issue) as issue, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(status) as status, latest(actor) as actor, latest(requested_at) as requested_at, latest(note) as note, latest(ai_brief) as ai_brief, latest(reply) as reply by finding_id
    | outputlookup dq_agent_ai_requests
]
| where finding_id="$tok_finding_id$"
| eval _color_rank=if(status="replied", 3, 1)
| table requested_at, finding_id, provider, status, _color_rank
"""

# A support ticket is drafted only when the person clicks Generate. The reply is
# returned to the page and is not written over the suggested fix.
Q_DQ_AI_TICKET = r"""
| makeresults
| eval ask="$tok_ai_ask$", finding_id="$tok_finding_id$", entity="$tok_entity$", issue="$tok_issue$", facts="$tok_ai_brief$", stanza="default"
""" + AI_CFG_RESOLVE + r"""
| where ask="ask" AND finding_id!="none" AND finding_id!="" AND finding_id!="placeholder" AND mode="provider" AND provider!="none" AND provider!="" AND key_ok=1
""" + AI_PROVIDER_ENDPOINT + r"""
| eval ai_brief="Write a Splunk Support ticket a person can copy and paste. Use only the facts below. Do not invent counts, dates, host names, or searches. If a number or date is not in the facts, write not measured. Do not include secrets, certificates, or HEC token values. Reply with only the markdown below, and put each heading on its own line. For Estate evidence and Measured effect, fill the parentheses with the collection method, the date, and the count. Under Estate evidence, include one sample search when the facts contain a check search; otherwise write No sample search applies. Facts: "+facts+". Ticket: ## Subject. ## Environment. ## Summary. ## Estate evidence (how it was collected, date, count). ## Measured effect (what was measured, time window, how many items). ## Documentation we relied on. ## Questions for Splunk. ## Impact. ## What we have not verified."
| eval is_ping=0
| splunkiqai
| eval ticket=if(ai_result="replied", ai_reply, "none")
| eval ticket_error=if(ai_result="replied", "none", coalesce(ai_error, "no reply"))
| fields - api_key
| table ticket, ticket_error
"""


# Returns nothing until LIST is clicked, so the panel stays hidden.
Q_DQ_AI_LIST = r"""
| inputlookup dq_agent_ai_suggestions
| lookup dq_agent_approvals finding_id OUTPUT decision AS rec_decision
| eval decision=case(rec_decision="approve", "approved", rec_decision="dismiss", "dismissed", 1=1, "open")
| eval recurring=coalesce(recurring, "no"), from_ai=provider." / ".model
| sort 0 -suggested_at
| table suggested_at, entity, issue, suggestion, recurring, first_suggested_at, from_ai, decision
| appendpipe [
    | stats count
    | where count=0
    | eval suggestion="No AI suggestions saved yet. Select a row in the work queue to get one."
    | fields - count
]
| eval _color_rank=3
| where "$tok_ai_list$"="show"
"""


Q_DQ_AI_MODELS = r"""
| inputlookup dq_agent_ai_models
| eval p=replace(lower("$tok_cfg_provider$"), "[^a-z]", "")
| eval p=if(p="" OR isnull(p), "none", p)
| where provider=p
| eval label=coalesce(model_label, model), value=model
| table label, value
| sort label
"""

# Writes only after SAVE is clicked. Empty page-load skips outputlookup.
# The key itself never reaches this search: bin/healthdash.py stores it in the
# credential store (storage/passwords) and passes only its length in the
# tok_cfg_save latch. The KV row records api_key="stored" (or "none") and key_len.
# Leave the key field blank to keep the stored key. A plaintext key left in KV by
# an older version is replaced with "none", so the person enters it again.
Q_DQ_AI_SAVE_CONFIG = r"""
| makeresults
""" + AI_SAVE_LATCH + r"""
| eval stanza="default", _key="default"
| lookup dq_agent_ai_config stanza OUTPUT inbox_index AS prev_inbox, inbox_sourcetype AS prev_st, endpoint AS prev_endpoint, api_key AS prev_key
""" + AI_FORM_CHOICE + r"""
| lookup dq_agent_ai_config stanza OUTPUT key_len AS prev_len
| eval api_key=case(provider="none", "none", key_len>0, "stored", prev_key="stored", "stored", 1=1, "none")
| eval key_len=case(api_key="none", 0, key_len>0, key_len, 1=1, coalesce(prev_len, 0))
| where save=want
| eval mode=if(provider="none", "off", "provider")
| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=coalesce(default_endpoint, prev_endpoint, "none")
""" + AI_ANTHROPIC_FIX + r"""
| eval inbox_index=coalesce(prev_inbox, "main")
| eval inbox_sourcetype=coalesce(prev_st, "splunk_iq_ai")
| eval updated_by="human_dashboard", updated_at=strftime(now(), "%Y-%m-%d %H:%M:%S"), note="ui_config"
| table _key, stanza, mode, provider, model, endpoint, api_key, key_len, inbox_index, inbox_sourcetype, updated_by, updated_at, note
| appendpipe [
    | inputlookup append=true dq_agent_ai_config
    | stats latest(mode) as mode, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(api_key) as api_key, latest(key_len) as key_len, latest(inbox_index) as inbox_index, latest(inbox_sourcetype) as inbox_sourcetype, latest(updated_by) as updated_by, latest(updated_at) as updated_at, latest(note) as note by stanza
    | eval _key=stanza
    | outputlookup dq_agent_ai_config
]
| where stanza="default"
| eval key_state=if(api_key="stored", "SET", "MISSING")
| eval _color_rank=3
| table updated_at, provider, model, key_state, mode, _color_rank
"""

# After SAVE, sends one short ping straight to the provider with the splunkiqai
# command (Python, runs on the search head) and records PASS/FAIL in dq_agent_ai_requests.
Q_DQ_AI_CONN_WRITE = r"""
| makeresults
""" + AI_SAVE_LATCH + r"""
| eval stanza="default"
| lookup dq_agent_ai_config stanza OUTPUT api_key AS prev_key, endpoint AS prev_endpoint
""" + AI_FORM_CHOICE + r"""
| eval api_key=if(provider="none", "none", coalesce(prev_key, "none"))
| lookup dq_agent_ai_providers provider OUTPUT default_endpoint
| eval endpoint=coalesce(default_endpoint, prev_endpoint, "none")
""" + AI_ANTHROPIC_FIX + r"""
| eval key_ok=if(api_key="stored", 1, 0)
| eval model_ok=if(model!="none" AND model!="", 1, 0)
| eval endpoint_ok=if(match(lower(coalesce(endpoint, "")), "^https://[a-z0-9]"), 1, 0)
| where save=want AND provider!="none" AND key_ok=1 AND model_ok=1 AND endpoint_ok=1
| eval finding_id="connection_test", entity="ai_setup", issue="connection_test", actor="human_dashboard"
| eval requested_at=strftime(now(), "%Y-%m-%d %H:%M:%S")
| eval ai_brief="Connection test. Reply with the single word PONG."
| eval is_ping=1
| splunkiqai
| eval status=if(ai_result="replied", "replied", "failed")
| eval note=if(ai_result="replied", "connection_test ok", "connection_test failed: ".coalesce(ai_error, "no reply"))
| eval reply=if(ai_result="replied", ai_reply, "none")
| table finding_id, entity, issue, provider, model, endpoint, status, actor, requested_at, note, ai_brief, reply
| appendpipe [
    | inputlookup append=true dq_agent_ai_requests
    | stats latest(entity) as entity, latest(issue) as issue, latest(provider) as provider, latest(model) as model, latest(endpoint) as endpoint, latest(status) as status, latest(actor) as actor, latest(requested_at) as requested_at, latest(note) as note, latest(ai_brief) as ai_brief, latest(reply) as reply by finding_id
    | outputlookup dq_agent_ai_requests
]
| where finding_id="connection_test"
| eval _color_rank=if(status="replied", 3, 1)
| table requested_at, finding_id, provider, status, _color_rank
"""

Q_DQ_AI_CONN_TEST = Q_DQ_AI_CFG_ROW + r"""
| lookup dq_agent_ai_providers provider OUTPUT provider_label, default_endpoint, notes
| eval endpoint=if(endpoint="none" OR endpoint="", coalesce(default_endpoint, "none"), endpoint)
""" + AI_ANTHROPIC_FIX + "\n" + AI_SETUP_FLAGS + r"""
| eval endpoint_https=if(match(lower(coalesce(endpoint, "")), "^https://[a-z0-9]"), 1, 0)
| eval key_shape=if(api_key="stored", "ok", "bad")
""" + AI_SETUP_STATE + r"""
| fields - api_key
| eval finding_id="connection_test"
| lookup dq_agent_ai_requests finding_id OUTPUT status AS ping_status, requested_at AS ping_at, note AS ping_note, provider AS ping_provider
| eval ping_match=if(coalesce(ping_provider, "") = provider, 1, 0)
| eval conn_status=case(
    ai_status="LOCAL", "SKIP",
    ai_status="FAILED", "FAIL",
    key_shape!="ok", "FAIL",
    endpoint_https!=1, "FAIL",
    ping_match=1 AND ping_status="replied", "PASS",
    ping_match=1 AND (ping_status="failed" OR ping_status="error"), "FAIL",
    1=1, "TESTING")
| eval conn_reason=case(
    conn_status="SKIP", "No provider is set. Connection test was not run.",
    ai_status="FAILED", setup_reason,
    key_shape!="ok", "Connection test failed: API key is missing or too short. Enter a key and click SAVE.",
    endpoint_https!=1, "Connection test failed: endpoint is not HTTPS. Set default_endpoint to an https URL in the provider catalog, then SAVE.",
    conn_status="PASS" AND provider="anthropic", "Connection test passed at ".ping_at.". Anthropic Messages API (https://api.anthropic.com/v1/messages) replied from this search head.",
    conn_status="PASS", "Connection test passed at ".ping_at.". ".coalesce(provider_label, provider)." replied from this search head.",
    conn_status="FAIL", coalesce(ping_note, "Connection test failed.")." Fix it, then click SAVE to test again.",
    1=1, "No connection test has run for this provider yet. Click SAVE to test.")
| eval tile_status=case(conn_status="SKIP", "LOCAL", conn_status="FAIL", "FAILED", 1=1, conn_status)
| eval status_color=ai_status
| eval _color_rank=case(conn_status="FAIL" OR ai_status="FAILED", 1, conn_status="TESTING", 2, 1=1, 3)
| table setup_reason, ai_status, conn_status, conn_reason, tile_status, status_color, mode, provider, provider_label, model, key_state, endpoint, inbox_index, inbox_sourcetype, notes, _color_rank
"""


Q_DQ_AI_REPLIES = r"""
| makeresults
| eval _gate="$tok_ai_ask$", finding_id="$tok_finding_id$"
| eval picked=if(finding_id!="none" AND finding_id!="" AND finding_id!="placeholder", 1, 0)
| lookup dq_agent_ai_requests finding_id OUTPUT status AS req_status, requested_at, provider, model, reply, note AS req_note
""".rstrip() + RECUR_HISTORY + r"""
""".rstrip() + DECISION_STATUS + r"""
| eval recurring=if(reopened=1, "RECURRING", recurring)
| eval earlier_ai_suggestion=coalesce(previous_at.": ".previous_suggestion, "none")
| eval ai_suggested_fix=case(
    picked=0, "Select a row in the work queue. The AI suggested fix fills in here automatically.",
    req_status="replied", reply,
    req_status="failed", "The AI could not answer: ".coalesce(req_note, "provider error").". Use the playbook fix above, or click the Fix cell in the row to ask again.",
    1=1, "Asking the AI provider for a suggested fix... If no provider is set, use the playbook fix above.")
| eval from_ai=if(req_status="replied", provider." / ".model, "none")
| eval _color_rank=case(req_status="replied", 3, req_status="failed", 1, 1=1, 2)
| table ai_suggested_fix, recurring, earlier_ai_suggestion, first_suggested_at, from_ai, requested_at, _color_rank
"""


APP_VERSION = "1.7.112"


# ---------------------------------------------------------------------------
# Saved searches (alerts) — rendered from the same search cores as the pages
# ---------------------------------------------------------------------------

SAVEDSEARCHES = ROOT / "default" / "savedsearches.conf"

SS_HEADER = """# GENERATED by tools/build_dashboards.py — edit the generator, not this file.
# Scheduled alerts are disabled on install so this app cannot email or page
# until an admin enables them and configures notification settings in Splunk Web.
# The "Exec Health Cache - ..." searches ship scheduled: they only refresh this
# app's KV Store caches so large estates load fast, and they never alert.
# Do not store SMTP passwords, API tokens, or Slack webhook URLs in this file.
"""

SS_INGESTION = (INGEST_PREDICT + r"""
| eval deviation_pct=if(prediction>0, round(((count-prediction)/prediction)*100, 1), 0)
| where isnotnull(lower) AND count < lower
""").strip()

SS_HOST_DROP = host_baseline_core() + r"""
| where baseline_state="ALERT"
| table _time, host, events, mean_vol, stdev_vol, lower_bound, z_score, baseline_state
"""

SS_HEC_SILENCE = hec_state_core() + r"""
| where hec_state="ALERT"
| table token, token_label, owner, baseline_eps, recent_events, silent_minutes
"""

SS_AGENT_DIGEST = Q_DQ_AGENT_FINDINGS + """
| where status="open"
| table severity, issue, entity, evidence, suggested_fix, playbook_name, confidence"""

# Shared alert settings. Per-entity alerts use digest_mode=0 because Splunk only
# applies alert.suppress.fields to per-result alerting.
SS_COMMON = [
    ("enableSched", "0"),
    ("realtime_schedule", "1"),
    ("schedule_window", "auto"),
    ("action.email", "0"),
    ("alert.expires", "24h"),
    ("alert.suppress", "1"),
    ("alert.track", "1"),
    # .conf names for the trigger condition; alert_type/alert_comparator/
    # alert_threshold are REST-only and Splunk logs them as invalid keys here.
    ("counttype", "number of events"),
    ("relation", "greater than"),
    ("quantity", "0"),
    ("request.ui_dispatch_view", "search"),
    ("display.general.type", "statistics"),
    ("display.page.search.tab", "statistics"),
]


def render_savedsearches() -> str:
    out = [SS_HEADER.rstrip("\n")]
    searches = ([(s, SS_COMMON) for s in page_saved_searches()]
                + [(s, CACHE_COMMON) for s in CACHE_SAVED_SEARCHES]
                + [(s, CACHE_COMMON) for s in SETUP_SAVED_SEARCHES])
    for (name, search, description, specific), common in searches:
        lines = [ln.rstrip() for ln in search.strip().splitlines() if ln.strip()]
        body = " \\\n".join(lines)
        out.append(f"\n[{name}]")
        out.append(f"search = {body}")
        out.append(f"description = {description}")
        merged = dict(common)
        merged.update(dict(specific))
        for key, value in sorted(merged.items()):
            out.append(f"{key} = {value}")
    return "\n".join(out) + "\n"


# Indexes named in the feed_catalog KV collection. An empty catalog searches a name that
# matches nothing, so these panels never fall through to every index.
def _catalog_indexes(state_clause: str) -> str:
    return (
        '[ | inputlookup feed_catalog where kind="index" AND (' + state_clause + ') '
        '| fields index '
        '| appendpipe [ | stats count | where count=0 | eval index="__no_feed_catalog__" ] '
        '| fields index | format ]'
    )


_FEED_STATES = 'expected_state="active" OR expected_state="catchall" OR expected_state="disabled_expected"'

Q_FEED_CATALOG = (
    "| tstats count max(_time) as last_epoch min(_time) as first_epoch where earliest=-30d@d latest=now "
    + _catalog_indexes(_FEED_STATES)
    + " by index sourcetype source\n"
    + r"""| lookup feed_catalog index OUTPUT expected_sourcetype expected_state min_silence_minutes notes
| where isnotnull(expected_state) AND expected_state!=""
| append [
    | inputlookup feed_catalog where kind="index"
    | where expected_state="active" OR expected_state="catchall" OR expected_state="disabled_expected"
    | eval is_stub=1
    | table index is_stub
]
| eventstats count as n by index
| where NOT (n>1 AND is_stub=1)
| eventstats max(last_epoch) as index_last by index
| lookup feed_catalog index OUTPUT expected_sourcetype expected_state min_silence_minutes notes
| eval thr=tonumber(min_silence_minutes)
| eval silent_min=if(isnotnull(last_epoch), round((now()-last_epoch)/60), null())
| eval index_silent_min=if(isnotnull(index_last), round((now()-index_last)/60), null())
| eval status=case(expected_state="catchall", "In the catch-all", isnull(last_epoch), "No events in 30 days", expected_state="disabled_expected", "Turned off on purpose", isnotnull(thr) AND index_silent_min>thr, "Gone quiet", isnotnull(thr) AND silent_min>thr, "Source gone quiet", expected_sourcetype!="" AND sourcetype!=expected_sourcetype, "Wrong sourcetype", isnotnull(first_epoch) AND first_epoch>relative_time(now(), "-7d"), "New this week", 1=1, "Healthy")
| eval last_event=strftime(last_epoch, "%F %T"), first_event=strftime(first_epoch, "%F %T")
| eval _color_rank=case(status="Gone quiet" OR status="No events in 30 days" OR status="Wrong sourcetype", 1, status="Source gone quiet" OR status="New this week" OR status="In the catch-all", 2, 1=1, 3)
| table index sourcetype source status last_event silent_min expected_sourcetype thr count first_event notes _color_rank
| sort _color_rank index -count
"""
)

Q_EMPTY_HOURS = (
    "| tstats count where earliest=-7d@h latest=@h "
    + _catalog_indexes('expected_state="active"')
    + " by _time index span=1h\n"
    + r"""| timechart span=1h sum(count) as count by index limit=0
| fillnull value=0
| untable _time index count
| stats count as hours, count(eval(count=0)) as empty_hours, max(eval(if(count=0, _time, null()))) as last_empty by index
| eval last_empty=if(isnotnull(last_empty), strftime(last_empty, "%F %T"), "")
| eval empty_pct=if(hours>0, round(100*empty_hours/hours, 1), 0)
| append [
    | inputlookup feed_catalog where kind="index" AND expected_state="active"
    | eval hours=round((relative_time(now(), "@h")-relative_time(now(), "-7d@h"))/3600, 0), empty_hours=hours, empty_pct=100, last_empty="", is_stub=1
    | table index hours empty_hours empty_pct last_empty is_stub
]
| eventstats count as n by index
| where NOT (n>1 AND is_stub=1)
| fields - n is_stub
| where index!="__no_feed_catalog__"
| eval _color_rank=if(empty_hours>0, 2, 3)
| sort 0 -empty_hours index
| table index hours empty_hours empty_pct last_empty _color_rank
"""
)

Q_QUARANTINE_DAILY = (
    "| tstats count where earliest=-7d@d latest=now "
    + _catalog_indexes('expected_state="catchall"')
    + " by _time sourcetype span=1d\n"
    + "| timechart span=1d sum(count) by sourcetype limit=15"
)

Q_QUARANTINE_ROWS = (
    "| tstats count max(_time) as last_epoch min(_time) as first_epoch where earliest=-7d@d latest=now "
    + _catalog_indexes('expected_state="catchall"')
    + " by index sourcetype source\n"
    + r"""| where index!="__no_feed_catalog__"
| eval last_event=strftime(last_epoch, "%F %T"), first_event=strftime(first_epoch, "%F %T")
| sort 0 index -count
| table index sourcetype source count first_event last_event
"""
)

HEC_CONF_LOAD_EVENTS = 'search index=_internal sourcetype=splunkd component=HttpInputDataHandler "Failed to load HEC token configuration"'
Q_HEC_CONF_LOAD = (HEC_CONF_LOAD_EVENTS + "\n| timechart span=1d count by host limit=10").strip()

Q_PARSE_LINEBREAK = r"""
search index=_internal sourcetype=splunkd component=LineBreakingProcessor log_level=WARN
| rex field=_raw "data_source=\"(?<data_source>[^\"]*)\".*data_sourcetype=\"(?<data_sourcetype>[^\"]*)\""
| stats count by data_source data_sourcetype
| sort 0 -count
| eval _color_rank=1
| table data_source data_sourcetype count _color_rank
""".strip()

Q_PARSE_TIME = r"""
search index=_internal sourcetype=splunkd component=DateParserVerbose log_level=WARN
| rex field=_raw "Context:\s*(?<context>.{0,160})"
| stats count by context
| sort 0 -count
| head 50
| eval _color_rank=1
| table context count _color_rank
""".strip()


# Installed app names only. The Knowledge objects filter fills from this so
# you can tick apps before the heavier inventory searches finish.
Q_KO_APP_NAMES = r"""
| rest `exec_health_ko_rest` /services/apps/local
| rename title AS app_name
| eval label=coalesce(label, app_name)
| table app_name, label
| sort 0 app_name
""".strip()

# Asks the saved AI provider how to disable unused knowledge objects. The facts
# come from the page (counts plus sample unused names). The search never disables
# anything; it returns a suggestion and an estimated savings range.
Q_KO_CLEANUP = ai_text_ask(r'''"Role: Splunk IQ Knowledge Object cleaner. Recommend which unused knowledge objects to disable to improve search-head performance. Do not delete anything. Do not disable splunk_exec_health, search, launcher, Technology Add-ons, SA or DA add-ons, CIM, ES, ITSI, SOAR, UBA, ESCU, or other Required objects. A human must confirm every disable. Use only the inventory facts. If a number is not in the facts, write not measured. When the facts include measured search-head load, base every savings range on it: disabling an app cannot save more than that app's measured share, unused dashboards save almost nothing because nobody opens them, and most savings come from scheduled searches and accelerations that still run. Name the measured numbers in each savings reason. Reply in under 600 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use: Priority actions, Leave alone. Then end with these lines and nothing after them, each on its own line, with fields separated by a semicolon. First exactly three savings lines, labeled as estimates not measurements: SAVE_CPU: low, medium, or high; rough percent range of search-head CPU such as 2-5%; confidence high, medium, or low; short reason. SAVE_SCHEDULED: low, medium, or high; rough percent range of scheduled-search load; confidence high, medium, or low; short reason. SAVE_MEMORY: low, medium, or high; rough percent range of search-head memory; confidence high, medium, or low; short reason. Then CONFIDENCE: high, medium, or low, then a short reason. Then SAVINGS: one sentence with the overall estimated range. Then one APP line for each app you recommend acting on, most important first, up to 15, using only app folder names from the facts: APP: app folder name; action (disable app, disable dashboards, disable macros, or review); short reason. Facts: "+facts+". Do not request secrets or HEC token values."''')

# Classify leftover unused app folders as KEEP (TA / premium / system) or REVIEW.
# The page already hid known prefixes; this pass catches odd folder names.
Q_KO_CLASSIFY = ai_text_ask(r'''"Role: Splunk IQ knowledge-object classifier. Decide which Splunk app folders must stay enabled for the platform, a Technology Add-on, a supporting add-on, or a premium product (ES, ITSI, SOAR, UBA, ESCU, CIM, DB Connect, Stream). KEEP those. REVIEW custom unused content. Reply with exactly two lines and nothing else. KEEP: comma-separated app folder names, or none. REVIEW: comma-separated app folder names, or none. Use only names from the facts. Facts: "+facts+". Do not request secrets."''')

# Measured search-head load by app over the last 7 days, used to ground the AI
# cleanup estimates and to rate their confidence. Platform instrumentation logs
# every search process every 10 seconds (component=PerProcess, with
# data.search_props app, type, provenance, role, sid), and the host every 10
# seconds (component=Hostwide: cpu_count, cpu_user_pct, cpu_system_pct, mem).
# pct_cpu is percent of one core, so one sample is pct_cpu/100*10 CPU-seconds.
# Only search heads count (role=head, and the Hostwide rows of those hosts).
# The ALL row holds the totals: capacity, busy percent, and coverage.
Q_KO_LOAD = r"""
search index=_introspection sourcetype=splunk_resource_usage ((component=PerProcess data.search_props.role=head data.search_props.sid=*) OR component=Hostwide)
| eval app=if(component="Hostwide", "ALL", coalesce('data.search_props.app', "unknown")), sid='data.search_props.sid'
| eval stype=lower(coalesce('data.search_props.type', "")), prov=lower(coalesce('data.search_props.provenance', ""))
| eval kind=case(component="Hostwide", "host", match(stype, "scheduled|summary"), "scheduled", match(stype, "acceleration"), "acceleration", match(prov, "^ui:"), "dashboard", 1=1, "adhoc")
| eval cpu_sec=if(kind!="host", tonumber('data.pct_cpu')/100*10, null()), mem_mb_sec=if(kind!="host", tonumber('data.mem_used')*10, null())
| eval busy=if(kind="host", tonumber('data.cpu_user_pct')+tonumber('data.cpu_system_pct'), null()), cores=if(kind="host", tonumber('data.cpu_count'), null()), host_mem=if(kind="host", tonumber('data.mem'), null())
| stats sum(cpu_sec) AS cpu_sec, sum(mem_mb_sec) AS mem_mb_sec, dc(sid) AS searches, sum(eval(if(kind="scheduled", cpu_sec, 0))) AS sched_cpu_sec, sum(eval(if(kind="acceleration", cpu_sec, 0))) AS accel_cpu_sec, sum(eval(if(kind="dashboard", cpu_sec, 0))) AS dash_cpu_sec, sum(eval(if(kind="adhoc", cpu_sec, 0))) AS adhoc_cpu_sec, avg(busy) AS busy, max(cores) AS cores, max(host_mem) AS host_mem, min(_time) AS t0, max(_time) AS t1 by host, app
| eventstats max(eval(if(app!="ALL", 1, 0))) AS is_head by host
| where is_head=1
| eval span_sec=if(app="ALL", t1-t0+10, null()), cap_cpu_sec=if(app="ALL", cores*span_sec, null()), used_cpu_sec=if(app="ALL", cores*span_sec*busy/100, null()), host_mem=if(app="ALL", host_mem, null())
| stats sum(cpu_sec) AS cpu_sec, sum(mem_mb_sec) AS mem_mb_sec, sum(searches) AS searches, sum(sched_cpu_sec) AS sched_cpu_sec, sum(accel_cpu_sec) AS accel_cpu_sec, sum(dash_cpu_sec) AS dash_cpu_sec, sum(adhoc_cpu_sec) AS adhoc_cpu_sec, sum(cap_cpu_sec) AS cap_cpu_sec, sum(used_cpu_sec) AS used_cpu_sec, sum(host_mem) AS host_mem, max(span_sec) AS span_sec, dc(host) AS hosts by app
| append [
    search index=_internal sourcetype=scheduler savedsearch_name=*
    | stats count(eval(status="success" OR status="completed")) AS sched_runs, count(eval(status="skipped")) AS skipped, sum(run_time) AS sched_run_sec, dc(savedsearch_name) AS sched_searches by app
    | appendpipe [ stats sum(sched_runs) AS sched_runs, sum(skipped) AS skipped, sum(sched_run_sec) AS sched_run_sec, sum(sched_searches) AS sched_searches | eval app="ALL" ]
]
| stats max(*) AS * by app
| eventstats max(eval(if(app="ALL", cap_cpu_sec, null()))) AS cap_all, max(eval(if(app="ALL", span_sec, null()))) AS span_all, max(eval(if(app="ALL", host_mem, null()))) AS mem_all, max(eval(if(app="ALL", sched_run_sec, null()))) AS sched_all, sum(eval(if(app!="ALL", cpu_sec, 0))) AS search_cpu_all
| fillnull value=0 cpu_sec mem_mb_sec searches sched_cpu_sec accel_cpu_sec dash_cpu_sec adhoc_cpu_sec sched_runs skipped sched_run_sec sched_searches
| eval cpu_sec=if(app="ALL", search_cpu_all, cpu_sec)
| eval cpu_pct=if(app="ALL", round(used_cpu_sec/cap_all*100, 2), round(cpu_sec/cap_all*100, 3))
| eval cpu_share=round(cpu_sec/search_cpu_all*100, 2)
| eval sched_cpu_pct=round(sched_cpu_sec/cap_all*100, 3), accel_cpu_pct=round(accel_cpu_sec/cap_all*100, 3), dash_cpu_pct=round(dash_cpu_sec/cap_all*100, 3), adhoc_cpu_pct=round(adhoc_cpu_sec/cap_all*100, 3)
| eval avg_mem_mb=round(mem_mb_sec/span_all, 1), mem_pct=round(mem_mb_sec/span_all/mem_all*100, 3)
| eval sched_share=round(sched_run_sec/sched_all*100, 2), sched_run_sec=round(sched_run_sec, 0), cpu_sec=round(cpu_sec, 0)
| eval coverage_days=round(span_all/86400, 1), hosts=if(app="ALL", hosts, null())
| eval _order=if(app="ALL", 0, 1)
| sort 0 _order -cpu_sec -sched_run_sec
| head 400
| table app, cpu_sec, cpu_pct, cpu_share, sched_cpu_pct, accel_cpu_pct, dash_cpu_pct, adhoc_cpu_pct, avg_mem_mb, mem_pct, searches, sched_runs, skipped, sched_run_sec, sched_searches, sched_share, hosts, coverage_days
""".strip()

# Usage inputs and status rules shared by the live knowledge-object searches and
# the cached variants that swap _KO_VIEW_HITS, _KO_APP_HITS, and _KO_SCHED for the cache.
KO_UI_PAGES = "search|reports|dashboards|alerts|home|job_manager|job_management|report|alert|search_job_inspector"
_KO_WEB = r"""search index=_internal (sourcetype=splunk_web_access OR sourcetype=splunkd_ui_access) method=GET status=200 earliest=-$tok_ko_window$"""
_KO_SCHED = r"""search index=_internal sourcetype=scheduler earliest=-$tok_ko_window$ savedsearch_name=*
    | stats max(_time) AS last_epoch by savedsearch_name
    | rename savedsearch_name AS ss"""
_KO_VIEW_HITS = _KO_WEB + r"""
    | rex field=uri_path "/app/(?<app_name>[^/]+)/(?<ko_name>[^/?]+)$"
    | where isnotnull(app_name) AND isnotnull(ko_name)
    | where NOT match(ko_name, "^(""" + KO_UI_PAGES + r""")$")
    | stats max(_time) AS last_epoch, count AS views, dc(user) AS users by app_name ko_name"""
_KO_APP_HITS = _KO_WEB + r"""
    | rex field=uri_path "/app/(?<app_name>[^/]+)/"
    | where isnotnull(app_name) AND app_name!="-" AND app_name!="launcher"
    | stats max(_time) AS last_epoch, count AS views, dc(user) AS users by app_name"""
KO_LAST_USED = r"""| eval src=mvjoin(src, "|")
| where match(src, "inv")
| eval last_used=if(isnotnull(last_epoch), strftime(last_epoch, "%Y-%m-%d %H:%M"), "never")"""
KO_RANK = r'| eval _color_rank=case(usage="Unused", 1, usage="Disabled", 2, 1=1, 3)'
KO_VIEW_STATUS = "\n".join((KO_LAST_USED, r"""| eval views=coalesce(views, 0), users=coalesce(users, 0), enabled=if(enabled=0, 0, 1)
| eval usage=case(enabled=0, "Disabled", isnull(last_epoch), "Unused", 1=1, "In use")""", KO_RANK))
KO_REF_STATUS = "\n".join((KO_LAST_USED, r"""| eval refs=coalesce(refs, 0), enabled=if(enabled=0, 0, 1)
| eval usage=case(enabled=0, "Disabled", refs=0, "Unused", 1=1, "In use")""", KO_RANK, r"""| sort 0 _color_rank app_name ko_name
| table app_name, ko_name, owner, sharing, last_used, refs, usage"""))

# Knowledge objects on this search head. Inventory is REST. Last used for
# dashboards and apps is UI access in _internal. Macros and lookup files are
# unused when no saved search in the look-back references them; last used is
# the latest scheduler run of a search that does.
Q_KO_DASHBOARDS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/data/ui/views
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval label=coalesce(label, ko_name)
| eval enabled=if((disabled="1" OR disabled="true") OR (isVisible="0" OR isVisible="false"), 0, 1)
| eval src="inv"
| fields app_name ko_name label owner sharing enabled src
| append [
    """ + _KO_VIEW_HITS + r"""
    | eval src="use"
]
| stats latest(label) AS label, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, max(last_epoch) AS last_epoch, max(views) AS views, max(users) AS users, values(src) AS src by app_name ko_name
""" + KO_VIEW_STATUS + r"""
| sort 0 _color_rank app_name ko_name
| table app_name, label, ko_name, owner, sharing, last_used, views, users, usage
""").strip()

Q_KO_APPS = (r"""
| rest `exec_health_ko_rest` /services/apps/local
| rename title AS app_name
| eval label=coalesce(label, app_name)
| eval enabled=if(disabled="1" OR disabled="true", 0, 1)
| eval visible=if(visible="1" OR visible="true", 1, 0)
| eval src="inv"
| fields app_name label owner enabled visible src version
| append [
    """ + _KO_APP_HITS + r"""
    | eval src="use"
]
| stats latest(label) AS label, latest(owner) AS owner, max(enabled) AS enabled, max(visible) AS visible, latest(version) AS version, max(last_epoch) AS last_epoch, max(views) AS views, max(users) AS users, values(src) AS src by app_name
""" + KO_VIEW_STATUS + r"""
| sort 0 _color_rank app_name
| table app_name, label, version, owner, visible, last_used, views, users, usage
""").strip()

Q_KO_MACROS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/admin/macros
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval enabled=if(disabled="1" OR disabled="true", 0, 1)
| eval simple=replace(ko_name, "\(.*", "")
| eval src="inv"
| fields app_name ko_name simple owner sharing enabled src
| append [
    | rest `exec_health_ko_rest` /servicesNS/-/-/saved/searches
    | fields title search
    | rex field=search max_match=0 "`(?<simple>[A-Za-z0-9_]+)"
    | mvexpand simple
    | eval ss=title, src="ref"
    | fields simple ss src
]
| append [
    """ + _KO_SCHED + r"""
    | eval src="run"
    | fields ss last_epoch src
]
| eventstats max(last_epoch) AS ss_last by ss
| stats latest(app_name) AS app_name, latest(ko_name) AS ko_name, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, dc(eval(if(src="ref", ss, null()))) AS refs, max(ss_last) AS last_epoch, values(src) AS src by simple
""" + KO_REF_STATUS + r"""
""").strip()

Q_KO_LOOKUPS = (r"""
| rest `exec_health_ko_rest` /servicesNS/-/-/data/lookup-table-files
| rename title AS ko_name, "eai:acl.app" AS app_name, "eai:acl.owner" AS owner, "eai:acl.sharing" AS sharing
| eval enabled=1, src="inv"
| fields app_name ko_name owner sharing enabled src
| append [
    | rest `exec_health_ko_rest` /servicesNS/-/-/saved/searches
    | fields title search
    | rex field=search max_match=0 "(?i)(?:inputlookup|outputlookup|lookup)\s+(?:(?:local|append|update|override|dedup|maxmatches|minmatches)=\S+\s+)*(?<file>[A-Za-z0-9_.-]+)"
    | mvexpand file
    | eval ss=title, ko_name=if(match(file, "\.(csv|kmz)$"), file, file.".csv"), src="ref"
    | fields ko_name ss src
]
| append [
    """ + _KO_SCHED + r"""
    | eval src="run"
    | fields ss last_epoch src
]
| eventstats max(last_epoch) AS ss_last by ss
| stats latest(app_name) AS app_name, latest(owner) AS owner, latest(sharing) AS sharing, max(enabled) AS enabled, dc(eval(if(src="ref", ss, null()))) AS refs, max(ss_last) AS last_epoch, values(src) AS src by ko_name
""" + KO_REF_STATUS + r"""
""").strip()


# Scheduler log rows for the app's cache and setup searches. The heal panel uses
# these to find scheduled slots that never ran. One row per run, not a list(),
# because list() is capped at 100 values and a */5 search has 288 runs a day.
Q_HEAL_RUNS = r"""
search index=_internal sourcetype=scheduler (savedsearch_name="Exec Health Cache - *" OR savedsearch_name="Exec Health Setup - *") earliest=-$tok_heal_window$
| eval run_epoch=_time
| fields savedsearch_name run_epoch
| sort 0 savedsearch_name run_epoch
""".strip()


# ---------------------------------------------------------------------------
# Alerts page. Apart from three kept on request (missing forwarders, queues, and
# skipped searches, which the Splunk Cloud Monitoring Console (CMC) also ships),
# it lists only alerts that CMC does not ship. CMC's preconfigured alerts (Splunk
# Cloud Platform Admin Manual: Use the Alerts dashboard) cover HEC 503 errors,
# bucket size and range, cache activity transfer, Universal and Heavy forwarder
# end of support, high-memory searches, TLS and mTLS faults, blocked indexer
# queues, ingest volume, new data in lastchanceindex, quarantined CSV lookups,
# S3 scan volume, skipped searches, storage capacity, SVC utilization, and
# missing forwarders. Nothing else below repeats one of those, and nothing is
# taken from the Enterprise Monitoring Console platform alerts beyond the
# queue threshold.
#
# Three groups: Splunk-documented hygiene and platform checks, and alerts that
# come from this app's own dashboards, built from the same SPL as the panel they
# name. "threshold" says which values are Splunk's and which are this app's own
# choice. They ship disabled (enableSched = 0, no email) like the Exec Health
# alerts above. Their names start "Exec Health Alert - ", not "Exec Health - ",
# so Self-heal never turns them on.
# ---------------------------------------------------------------------------

ALERT_PREFIX = "Exec Health Alert - "

DOC_DATA_QUALITY = ("Splunk Enterprise Monitoring Console reference: Indexing: Inputs: Data Quality",
                    "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/monitoring-console-dashboard-reference/indexing-inputs-data-quality")
DOC_CUSTOM_INDEXES = ("Splunk Enterprise Managing Indexers: Create custom indexes",
                      "https://help.splunk.com/en/splunk-enterprise/administer/manage-indexers-and-indexer-clusters/10.4/manage-indexes/create-custom-indexes")
DOC_INDEXES_CONF = ("Splunk Enterprise Admin Manual: indexes.conf (lastChanceIndex)",
                    "https://help.splunk.com/en/splunk-enterprise/administer/admin-manual/10.0/configuration-file-reference/10.0.12-configuration-file-reference/indexes.conf")


DOC_PLATFORM = ("Splunk Enterprise Monitoring: Enable and configure platform alerts",
                "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/configure-the-monitoring-console/enable-and-configure-platform-alerts")
DOC_FORWARDERS = ("Splunk Enterprise Monitoring Console reference: Forwarders",
                  "https://help.splunk.com/en/splunk-enterprise/administer/monitor/10.4/monitoring-console-dashboard-reference/forwarders")
DOC_CLOUD_HEALTH = ("Splunk Cloud Platform Admin Manual: Use the Health dashboard",
                    "https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.7/monitor-your-splunk-cloud-platform-deployment/use-the-health-dashboard")
DOC_HEALTH_REPORT = ("Splunk Cloud Platform Admin Manual: Monitor your deployment with the splunkd health report",
                     "https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.7/monitor-your-splunk-cloud-platform-deployment/monitor-your-deployment-with-the-splunkd-health-report")


def _dashboard(title: str, view: str) -> tuple:
    """The page in this app that shows the panel an alert was built from."""
    return (f"Splunk IQ: {title}", f"/app/splunk_exec_health/{view}")


DASH_EXEC = _dashboard("Executive Overview", "executive_overview")
DASH_HOST = _dashboard("Host Heartbeat & Instance Health", "host_heartbeat")
DASH_HEC = _dashboard("HEC Token Performance", "hec_performance")
DASH_SC4S = _dashboard("SC4S Syslog & Edge/Ingest Processors", "sc4s_edge")
DASH_TOPO = _dashboard("Data Topology", "data_topology")
DASH_AGENT = _dashboard("Data Quality Agent", "data_quality_agent")

# A row per event source, newest first. Used by the main-index alert.
_INDEX_ROWS = r"""| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -count
| head 200
| table index, sourcetype, host, source, count, last_seen"""

ALERT_MAIN_INDEX = r"""| tstats count max(_time) as last_epoch where `exec_health_default_index` by index, sourcetype, host, source
| search NOT (`exec_health_main_expected`)
""" + _INDEX_ROWS

ALERT_MISSING_INDEX = r"""search index=_internal sourcetype=splunkd "unconfigured/disabled/deleted index"
| rex "index=(?<target_index>[^\s,]+)"
| rex "source=\"(?:source::)?(?<data_source>[^\"]*)\""
| rex "host=\"(?:host::)?(?<data_host>[^\"]*)\""
| rex "sourcetype=\"(?:sourcetype::)?(?<data_sourcetype>[^\"]*)\""
| stats count, max(_time) as last_epoch, values(host) as reported_by by target_index, data_sourcetype, data_host, data_source
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -count
| head 200
| table target_index, data_sourcetype, data_host, data_source, count, last_seen, reported_by"""

ALERT_DATA_QUALITY = r"""search index=_internal sourcetype=splunkd (component=LineBreakingProcessor OR component=DateParserVerbose OR component=AggregatorMiningProcessor) (log_level=WARN OR log_level=ERROR)
| rex "data_source=\"(?<data_source>[^\"]*)\""
| rex "data_host=\"(?<data_host>[^\"]*)\""
| rex "data_sourcetype=\"(?<data_sourcetype>[^\"]*)\""
| rex "Context: source=(?<ctx_source>[^|]*)\|host=(?<ctx_host>[^|]*)\|(?<ctx_sourcetype>[^|]*)\|"
| eval data_source=coalesce(data_source, ctx_source, "unknown"), data_host=coalesce(data_host, ctx_host, "unknown"), data_sourcetype=coalesce(data_sourcetype, ctx_sourcetype, "unknown")
| eval issue=case(component="LineBreakingProcessor", "line breaking", component="DateParserVerbose", "timestamp extraction", component="AggregatorMiningProcessor", "line merging", 1=1, component)
| stats count, max(_time) as last_epoch, latest(_raw) as example by issue, data_sourcetype, data_source, data_host
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S"), example=substr(example, 1, 300)
| sort 0 -count
| head 100
| table issue, data_sourcetype, data_source, data_host, count, last_seen, example"""

# Kept on request even though CMC ships a similar alert: missing forwarders,
# blocked queues, and skipped searches.
ALERT_FORWARDERS = r"""search index=_internal source=*metrics.log* group=tcpin_connections
| eval forwarder=coalesce(hostname, sourceHost, sourceIp)
| stats max(_time) as last_epoch, latest(fwdType) as fwd_type, latest(version) as version, latest(sourceIp) as source_ip by forwarder
| eval minutes_silent=round((now()-last_epoch)/60, 0), last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| where minutes_silent>15
| sort 0 -minutes_silent
| table forwarder, fwd_type, version, source_ip, last_seen, minutes_silent"""

ALERT_QUEUES = r"""search index=_internal source=*metrics.log* group=queue
| where max_size_kb>0
| eval fill_pct=current_size_kb/max_size_kb*100
| stats avg(fill_pct) as avg_fill_pct, max(fill_pct) as max_fill_pct by host, name
| eval avg_fill_pct=round(avg_fill_pct, 1), max_fill_pct=round(max_fill_pct, 1)
| where avg_fill_pct>=90
| rename name as queue
| sort 0 -avg_fill_pct
| table host, queue, avg_fill_pct, max_fill_pct"""

ALERT_SKIPPED = r"""search index=_internal sourcetype=scheduler status=* status!=continued
| eval skipped=if(status="skipped", 1, 0)
| eventstats sum(skipped) as all_skipped, count as all_runs
| eval overall_skipped_pct=round(all_skipped/all_runs*100, 1)
| where overall_skipped_pct>25 AND skipped=1
| stats count as skips, max(overall_skipped_pct) as overall_skipped_pct by app, savedsearch_name, reason
| sort 0 -skips
| head 50
| table app, savedsearch_name, reason, skips, overall_skipped_pct"""

# From the dashboards. Each one reuses the panel's own SPL, then keeps the rows
# the panel colors red.

# Executive overview: the area verdict, read from the status-by-area cache. Rows
# older than an hour are ignored, so a stopped cache cannot repeat an old verdict.
ALERT_AREA_RED = r"""| inputlookup exec_health_cache_areas
| where status="RED"
| append [ | inputlookup exec_health_cache_meta where dataset="areas" | eval cache_age_min=round((now()-tonumber(cached_at))/60, 0) | fields cache_age_min ]
| eventstats max(cache_age_min) as cache_age_min
| where isnotnull(area) AND cache_age_min<=60
| table area, status, detail, cache_age_min"""

# Executive overview: last full hour against the same hour on earlier days.
ALERT_INDEX_BELOW_USUAL = season_core("index") + r"""
| where season_state="BELOW"
| table index, hour, events, typical, lower, samples"""

# Executive overview: indexes the feed catalog marks active that indexed nothing
# in the last complete hour. The catalog index list is the same subsearch the
# Empty hours panel uses.
ALERT_EXPECTED_EMPTY = ("| tstats count where earliest=-1h@h latest=@h " + _catalog_indexes('expected_state="active"') + " by index\n"
                        + r"""| append [ | inputlookup feed_catalog where kind="index" AND expected_state="active" | fields index | eval count=0 ]
| stats sum(count) as events by index
| where events=0 AND index!="__no_feed_catalog__"
| table index, events""")

# Host Heartbeat: one alert for a host that stopped, whichever way it shows. It is the
# agent's own host check (learned heartbeat gap, stopped input, host down, data silent
# while the heartbeat is fresh), so the alert and the agent queue cannot disagree.
ALERT_HOST_LIVENESS = host_liveness_findings() + """
| rename entity as host
| table host, issue, evidence, suggested_fix"""

# Host Heartbeat: ingestion latency, every host, red states only.
ALERT_LATENCY = Q_LATENCY.replace("$host_filter$", "*") + r"""
| where latency_state="HIGH" OR latency_state="CLOCK AHEAD"
| table host, events, avg_lag_sec, p95_lag_sec, max_lag_sec, latency_state"""

# HEC: rejected requests. "Server is busy" (reply 9) is a 503, which CMC alerts on.
ALERT_HEC_REJECTS = Q_HEC_INPUT_ERRORS + r"""
| where reply_label!="Server is busy"
| table data_source, token_label, splunk_index, sourcetype, reply_label, errors, events_processed, status_message"""

ALERT_HEC_CONFIG_LOAD = HEC_CONF_LOAD_EVENTS + r"""
| stats count, max(_time) as last_epoch by host
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -count
| table host, count, last_seen"""

# SC4S and Edge Processor. One alert for the three Edge failures: export errors, a
# queue 80% full or more, and events in with none out. Same rows as the agent finding.
ALERT_EDGE_UNHEALTHY = EDGE_UNHEALTHY_ROWS + r"""
| eval problem=mvjoin(mvappend(if(export_errors_per_sec>0, "export errors", null()), if(queue_fill_pct>=80, "queue 80% full or more", null()), if(events_in_eps>0 AND events_out_eps=0, "events in, none out", null())), "; ")
| sort 0 -queue_fill_pct
| table host, problem, queue_fill_pct, export_errors_per_sec, events_in_eps, events_out_eps"""

ALERT_SC4S_QUIET = r"""| tstats count, max(_time) as last_epoch where index=`exec_health_idx` `exec_health_syslog` earliest=-24h latest=now by host, sourcetype
| eval silent_sec=now()-last_epoch
| where silent_sec>`exec_health_silence_sec`
| eval silent_min=round(silent_sec/60, 0), last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -silent_min
| table host, sourcetype, count, last_seen, silent_min"""

ALERT_SC4S_ERRORS = Q_SC4S_ERRORS + r"""
| table host, sourcetype, issues"""

# Data Topology: the feed catalog. Catch-all rows are left out; CMC alerts on
# data in lastchanceindex.
def _feed_alert(*statuses: str) -> str:
    keep = " OR ".join(f'status="{s}"' for s in statuses)
    return Q_FEED_CATALOG.rstrip() + f"""
| where {keep}
| table index, sourcetype, source, status, last_event, silent_min, thr, expected_sourcetype, count, notes"""


ALERT_FEED_QUIET = _feed_alert("Gone quiet", "Source gone quiet", "No events in 30 days")
ALERT_FEED_WRONG_SOURCETYPE = _feed_alert("Wrong sourcetype")

# Self-heal: this app's own scheduled searches. A run that did not end in success.
ALERT_CACHE_MISSED = r"""search index=_internal sourcetype=scheduler app=splunk_exec_health (savedsearch_name="Exec Health Cache - *" OR savedsearch_name="Exec Health Setup - *") status=* status!=success status!=continued status!=delegated_remote status!=delegated_remote_completion
| stats count as runs, max(_time) as last_epoch, latest(reason) as reason by savedsearch_name, status
| eval last_seen=strftime(last_epoch, "%Y-%m-%d %H:%M:%S")
| sort 0 -runs
| table savedsearch_name, status, runs, reason, last_seen"""

# id, title, area, scope, checks, threshold, docs, search, schedule, page window, severity
PAGE_ALERTS = [
    {
        "id": "ingestion_predict", "name": "Exec Health - Ingestion below predicted lower bound",
        "title": "Ingestion below the predicted lower bound", "area": "Ingestion volume",
        "scope": "Cloud and Enterprise",
        "checks": "Total indexed volume in the last complete hour against the predict command fitted to the previous 7 days. It fires when the hour is under the 95% lower bound, so weekend and after-hours cycles are expected rather than flagged.",
        "threshold": "The 95% lower bound is predict's own band. Fitting 7 days with the LLP5 algorithm and scoring the last complete hour are this app's choice.",
        "docs": [DASH_EXEC],
        "agent": ["Ingestion below learned predict() bound"],
        "search": SS_INGESTION, "cron": "7 * * * *", "earliest": "-7d@h", "latest": "@h",
        "page_earliest": "-7d@h", "severity": "4",
    },
    {
        "id": "host_volume", "name": "Exec Health - Host volume 2-sigma drop",
        "title": "Host volume far below its own last 24 hours", "area": "Hosts and forwarders",
        "scope": "Cloud and Enterprise",
        "checks": "Each host's volume in the latest complete 15-minute bucket against that host's prior 24 hours. It is zero-filled, so a host that falls to 0 events is caught.",
        "threshold": "Fires when volume is more than exec_health_sigma (default 2) standard deviations below the host's mean. The sigma, the 24-hour baseline, and the 15-minute bucket are this app's choice.",
        "docs": [DASH_HOST],
        "agent": ["Host volume below learned 2-sigma bound"],
        "search": SS_HOST_DROP, "cron": "*/15 * * * *", "earliest": "-25h@m", "latest": "@m",
        "page_earliest": "-25h@m", "severity": "4",
        "settings": [("alert.digest_mode", "0"), ("alert.suppress.fields", "host")],
    },
    {
        "id": "hec_silence", "name": "Exec Health - HEC token silence",
        "title": "HEC token went silent", "area": "HEC",
        "scope": "Cloud and Enterprise",
        "checks": "HEC tokens whose previous hour averaged at least exec_health_hec_baseline_eps events per second and that sent nothing in the last exec_health_hec_silence_min complete minutes.",
        "threshold": "The defaults are 100 events per second and 5 minutes. Both are this app's choice; set the macros to suit your tokens.",
        "docs": [DASH_HEC],
        "agent": ["HEC token silent vs learned baseline"],
        "search": SS_HEC_SILENCE, "cron": "*/5 * * * *", "earliest": "-2h@m", "latest": "-1m@m",
        "page_earliest": "-2h@m", "severity": "5",
        "settings": [("alert.digest_mode", "0"), ("alert.suppress.fields", "token"), ("alert.suppress.period", "30m")],
    },
    {
        "id": "agent_digest", "name": "Exec Health - Data quality agent report",
        "title": "Open Data Quality Agent findings (one digest)", "area": "Summary",
        "scope": "Cloud and Enterprise",
        "checks": "Everything still open in the Data Quality Agent queue, one row per finding with its evidence and suggested fix. It repeats the checks behind every alert marked Also in the agent, and adds four checks that have no alert of their own: an instance health feature that is not green, search CPU, no live events in 15 minutes, and daily ingestion below its 7-day average.",
        "threshold": "Each finding keeps the threshold of its own check; the digest adds none. A finding closed with Approve or Dismiss stays out for 24 hours. Enable this one for a single email, or enable the individual alerts for the areas you page separately. Enabling both sends the same problem twice.",
        "docs": [DASH_AGENT],
        "agent": ["*"],
        "search": SS_AGENT_DIGEST, "cron": "12 * * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "main_index", "title": "Data landing in the default index (main)", "area": "Index and data onboarding",
        "scope": "Cloud and Enterprise",
        "checks": "Events written to main in the last hour, by index, sourcetype, host, and source. Splunk sends an input to main when it names no index, so this usually means an input, HEC token, or forwarder app is missing its index setting.",
        "threshold": "Splunk documents main as the default index for inputs that do not specify one, and says to set index in the input stanza. Firing on any event is this app's choice. Set exec_health_main_expected to the sourcetypes you do expect in main.",
        "docs": [DOC_CUSTOM_INDEXES],
        "search": ALERT_MAIN_INDEX, "cron": "17 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "3",
    },
    {
        "id": "missing_index", "title": "Events sent to an index that does not exist", "area": "Index and data onboarding",
        "scope": "Cloud and Enterprise",
        "checks": "splunkd.log warnings that an event arrived for an unconfigured, disabled, or deleted index. Without a last chance index those events are dropped.",
        "threshold": "Splunk documents that events sent to an index that does not exist are dropped, so create the index first. Matching the warning text unconfigured/disabled/deleted index is this app's choice; confirm the text on your version. Any event fires.",
        "docs": [DOC_CUSTOM_INDEXES, DOC_INDEXES_CONF],
        "search": ALERT_MISSING_INDEX, "cron": "21 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "data_quality", "title": "Event-processing issues (line breaking, timestamps, line merging)", "area": "Index and data onboarding",
        "scope": "Cloud and Enterprise",
        "checks": "WARN and ERROR lines in splunkd.log from the line breaker (LineBreakingProcessor), timestamp parser (DateParserVerbose), and line merger (AggregatorMiningProcessor), by sourcetype, source, and host.",
        "threshold": "The Monitoring Console Data Quality dashboard reads splunkd.log for line breaking, timestamp extraction, and line merging issues by sourcetype. It sets no threshold and ships no alert for it. The component names and firing on any event are this app's choice.",
        "docs": [DOC_DATA_QUALITY],
        "search": ALERT_DATA_QUALITY, "cron": "23 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "3",
    },
    {
        "id": "missing_forwarders", "title": "Missing forwarders", "area": "Hosts and forwarders",
        "scope": "Cloud and Enterprise",
        "checks": "Forwarders that connected to an indexer in the last 24 hours (metrics.log tcpin_connections) but not in the last 15 minutes.",
        "threshold": "The Monitoring Console counts a forwarder as active when it connected in the last 15 minutes, and its platform alert fires when one or more forwarders are missing. The 24-hour look-back that defines a known forwarder is this app's choice. CMC ships its own SIM Alerts - Missing Forwarders; this one is kept as well.",
        "docs": [DOC_PLATFORM, DOC_FORWARDERS],
        "search": ALERT_FORWARDERS, "cron": "*/15 * * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "saturated_queues", "title": "Saturated event-processing queues", "area": "Platform",
        "scope": "Cloud and Enterprise",
        "checks": "Indexing queues (metrics.log group=queue) whose fill percentage, averaged over the last 15 minutes, is 90% or more.",
        "threshold": "90% averaged over 15 minutes is the Monitoring Console platform alert threshold. CMC's Indexers blocked queues alert is similar but fires when 50% or more of stack indexers are blocked; this one is kept as well.",
        "docs": [DOC_PLATFORM],
        "search": ALERT_QUEUES, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "skipped_searches", "title": "Skipped search percentage above 25%", "area": "Platform",
        "scope": "Cloud and Enterprise",
        "checks": "Share of scheduled search runs that were skipped in the last 24 hours. When it is above 25%, lists the skipped searches by app and skip reason.",
        "threshold": "25% is the Splunk Cloud Health dashboard threshold. The splunkd health report also measures skipped searches over the last 24 hours. Counting every scheduler status except continued as a run is this app's choice. CMC ships its own Skipped search percentage alert; this one is kept as well.",
        "docs": [DOC_CLOUD_HEALTH, DOC_HEALTH_REPORT],
        "search": ALERT_SKIPPED, "cron": "35 */3 * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "area_red", "title": "Executive overview shows a RED area", "area": "Summary",
        "scope": "Cloud and Enterprise",
        "checks": "Areas on the Executive overview whose status is RED, with the reason shown under the area card. This is the roll-up: an area goes RED when one of its checks does, so it summarizes the detail alerts below it. Turn it on alone for one short message, or use the detail alerts to see which host, index, or token. It reads the status-by-area cache, so the alert costs one lookup read.",
        "threshold": "RED is the Executive overview's own rule: a check in that area scored 0. This app's choice throughout. Cache rows older than 60 minutes are ignored, so a stopped cache cannot repeat an old verdict. It needs the Exec Health Cache - Status by area search, which ships enabled.",
        "docs": [DASH_EXEC],
        "search": ALERT_AREA_RED, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "5",
    },
    {
        "id": "index_below_usual", "title": "Index volume below its usual for this hour", "area": "Ingestion volume",
        "scope": "Cloud and Enterprise",
        "checks": "Indexes whose last complete hour is below what that index usually has in the same hour of the day, learned from the previous 8 days.",
        "threshold": "This app's own rule: below the same-hour mean minus exec_health_sigma standard deviations, for an index that usually has more than 10 events in that hour. Indexes with fewer than exec_health_season_samples earlier hours are still learning and are skipped.",
        "docs": [DASH_EXEC],
        "agent": ["Index volume below the usual level for this hour", "Index volume below 7-day moving average"],
        "search": ALERT_INDEX_BELOW_USUAL, "cron": "9 * * * *", "earliest": "-8d@h", "latest": "@h",
        "page_earliest": "-8d@h", "severity": "4",
    },
    {
        "id": "expected_index_empty", "title": "Expected index received no events in the last full hour", "area": "Ingestion volume",
        "scope": "Cloud and Enterprise",
        "checks": "Indexes that your feed catalog marks active and that indexed nothing in the last complete hour. The catalog is the Feeds you expect list on Data Topology.",
        "threshold": "Any such index fires. The list is yours: with no index marked active, the alert never fires. An index that is quiet by design for an hour will fire, so mark it with a different state in the catalog.",
        "docs": [DASH_EXEC, DASH_TOPO],
        "search": ALERT_EXPECTED_EMPTY, "cron": "13 * * * *", "earliest": "-1h@h", "latest": "@h",
        "page_earliest": "-1h@h", "severity": "4",
    },
    {
        "id": "host_liveness", "title": "Host silent, down, or off its usual pattern", "area": "Hosts and forwarders",
        "scope": "Cloud and Enterprise",
        "checks": "One row per host that has stopped, whichever way it shows: its _internal heartbeat gap is longer than that host's own usual gap, it is still phoning home but this hour's events are below that hour's usual level (a stopped input), it is down (no heartbeat and no data), or its data is silent while its heartbeat is fresh.",
        "threshold": "This app's own rules. The heartbeat bound is twice the host's 95th-percentile gap or three times its median gap, whichever is larger, once the host has exec_health_heartbeat_samples gaps and 24 hours of history. The stopped-input rule uses exec_health_sigma and exec_health_season_samples. A host still learning stays on the fixed cutoffs exec_health_heartbeat_sec and exec_health_silence_sec. It differs from the missing-forwarders alert, which watches forwarder connections to the indexers.",
        "docs": [DASH_HOST],
        "agent": ["Heartbeat gap outside this host's usual pattern", "Host is phoning home, but this hour is below its usual ingest", "Host down \u2014 no heartbeat and no indexed data", "Host data silent while heartbeat is fresh"],
        "search": ALERT_HOST_LIVENESS, "cron": "*/30 * * * *", "earliest": "-7d@h", "latest": "now",
        "page_earliest": "-8d@h", "severity": "4",
    },
    {
        "id": "ingest_latency", "title": "Ingestion latency high or clock ahead", "area": "Hosts and forwarders",
        "scope": "Cloud and Enterprise",
        "checks": "Hosts whose 95th-percentile delay between event time and index time over the last 15 minutes is high, or whose event times run ahead of index time.",
        "threshold": "This app's own rule. exec_health_latency_sec (default 300 seconds) is the delayed level; high is three times it. Clock ahead means event times more than 5 minutes ahead of index time.",
        "docs": [DASH_HOST],
        "search": ALERT_LATENCY, "cron": "*/15 * * * *", "earliest": "-15m@m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "hec_rejects", "title": "HEC requests rejected by the collector", "area": "HEC",
        "scope": "Cloud and Enterprise",
        "checks": "HttpInputDataHandler warnings and errors in splunkd.log by client, token, index, and sourcetype: disabled or invalid token, incorrect index, invalid data format, and similar. Replies of Server is busy (503) are left out, because the CMC 503 alert covers them.",
        "threshold": "Any rejected request fires. Counting WARN and ERROR lines and any non-zero reply code is this app's choice. The reply code names are those on the HEC Token Performance page.",
        "docs": [DASH_HEC],
        "search": ALERT_HEC_REJECTS, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "hec_config_load", "title": "HEC token configuration failed to load", "area": "HEC",
        "scope": "Cloud and Enterprise",
        "checks": "splunkd.log lines from HttpInputDataHandler saying it failed to load the HEC token configuration, by host.",
        "threshold": "Any line fires. Matching the text Failed to load HEC token configuration is this app's choice; confirm it on your version.",
        "docs": [DASH_HEC],
        "search": ALERT_HEC_CONFIG_LOAD, "cron": "29 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "edge_unhealthy", "title": "Edge Processor queue filling, failing to export, or sending nothing", "area": "SC4S and Edge Processor",
        "scope": "Cloud and Enterprise (needs Edge Processor metrics in _metrics)",
        "checks": "Edge Processor hosts that, over the last 15 minutes, report errors exporting to a destination, have a queue 80% full or more, or take events in but send none out. The problem column says which.",
        "threshold": "80% and any export error are the red level on the SC4S & Edge page, and events in with none out is the rule its area uses for RED. This app's own rules. Filtering that drops everything looks the same as a stalled output. CMC has no Edge Processor alert.",
        "docs": [DASH_SC4S],
        "agent": ["Edge / Ingest Processor queue or export unhealthy"],
        "search": ALERT_EDGE_UNHEALTHY, "cron": "*/15 * * * *", "earliest": "-15m", "latest": "now",
        "page_earliest": "-15m", "severity": "4",
    },
    {
        "id": "sc4s_quiet", "title": "SC4S syslog source gone quiet", "area": "SC4S and Edge Processor",
        "scope": "Cloud and Enterprise",
        "checks": "Host and sourcetype pairs that sent syslog or SC4S events in the last 24 hours but none for longer than the silence limit. Events read from a file by a forwarder are not syslog and are not counted.",
        "threshold": "This app's own rule. The limit is exec_health_silence_sec (default 3600 seconds). The filter is the exec_health_syslog macro: the exec_health_sc4s sourcetypes, minus any event whose source is a file path. Set the macros to your exact sourcetypes if you know them.",
        "docs": [DASH_SC4S],
        "search": ALERT_SC4S_QUIET, "cron": "*/15 * * * *", "earliest": "-24h", "latest": "now",
        "page_earliest": "-24h", "severity": "4",
    },
    {
        "id": "sc4s_errors", "title": "SC4S error or warning messages", "area": "SC4S and Edge Processor",
        "scope": "Cloud and Enterprise",
        "checks": "SC4S and syslog events in the last hour that contain error, warn, fail, connection refused, hang, or dropped, by host and sourcetype. It reads raw events only where tstats found SC4S data.",
        "threshold": "Any match fires. The word list is this app's choice and also matches ordinary messages that use those words.",
        "docs": [DASH_SC4S],
        "agent": ["SC4S / syslog errors in the last 15 minutes"],
        "search": ALERT_SC4S_ERRORS, "cron": "31 * * * *", "earliest": "-60m@m", "latest": "@m",
        "page_earliest": "-60m", "severity": "3",
    },
    {
        "id": "feed_quiet", "title": "Expected feed gone quiet or missing", "area": "Feeds you expect",
        "scope": "Cloud and Enterprise",
        "checks": "Rows of your feed catalog whose index, or a single source in it, has been silent longer than that row's limit, and rows with no events in 30 days.",
        "threshold": "The limit is the min_silence_minutes you set on each catalog row; a row without one is not judged for silence. Rows in the catch-all are left out because CMC alerts on lastchanceindex. The statuses are this app's own.",
        "docs": [DASH_TOPO],
        "search": ALERT_FEED_QUIET, "cron": "41 * * * *", "earliest": "-30d@d", "latest": "now",
        "page_earliest": "-30d@d", "severity": "4",
    },
    {
        "id": "feed_wrong_sourcetype", "title": "Expected feed arriving with the wrong sourcetype", "area": "Feeds you expect",
        "scope": "Cloud and Enterprise",
        "checks": "Catalog rows where events arrive in the expected index with a sourcetype other than the one you recorded.",
        "threshold": "Any mismatch fires. The expected sourcetype is yours to set in the feed catalog; a row without one is not judged.",
        "docs": [DASH_TOPO],
        "search": ALERT_FEED_WRONG_SOURCETYPE, "cron": "47 5 * * *", "earliest": "-30d@d", "latest": "now",
        "page_earliest": "-30d@d", "severity": "3",
    },
    {
        "id": "cache_missed", "title": "Splunk IQ cache or setup search skipped or failed", "area": "Platform",
        "scope": "Cloud and Enterprise",
        "checks": "Runs of this app's own Exec Health Cache and Setup searches in the last 4 hours that did not end in success, with the reason the scheduler gave.",
        "threshold": "Any run that is not success, continued, or delegated fires. This app's own rule. A skipped cache search means pages fall back to the slower live search until it runs again.",
        "docs": [DASH_HOST],
        "search": ALERT_CACHE_MISSED, "cron": "37 * * * *", "earliest": "-4h", "latest": "now",
        "page_earliest": "-4h", "severity": "3",
    },
]


# The page shows alerts under their area heading in this order: the summary first,
# then what comes in, then the hosts and inputs that feed it, then the platform.
PAGE_ORDER = [
    "area_red", "agent_digest",
    "ingestion_predict", "index_below_usual", "expected_index_empty",
    "feed_quiet", "feed_wrong_sourcetype",
    "host_liveness", "host_volume", "ingest_latency", "missing_forwarders",
    "main_index", "missing_index", "data_quality",
    "hec_silence", "hec_rejects", "hec_config_load",
    "edge_unhealthy", "sc4s_quiet", "sc4s_errors",
    "saturated_queues", "skipped_searches", "cache_missed",
]
if sorted(PAGE_ORDER) != sorted(a["id"] for a in PAGE_ALERTS):
    raise SystemExit("PAGE_ORDER and PAGE_ALERTS differ: " + str(sorted(set(PAGE_ORDER) ^ {a["id"] for a in PAGE_ALERTS})))
PAGE_ALERTS.sort(key=lambda a: PAGE_ORDER.index(a["id"]))
_seen = []
for _a in PAGE_ALERTS:
    if _a["area"] not in _seen:
        _seen.append(_a["area"])
    elif _seen[-1] != _a["area"]:
        raise SystemExit(f"alerts of area {_a['area']!r} are not together in PAGE_ORDER")


def alert_name(alert: dict) -> str:
    # Three alerts and the digest keep the saved-search names they shipped with, so an
    # install that already enabled one keeps its schedule and email action.
    return alert.get("name") or ALERT_PREFIX + alert["title"]


def _alert_description(alert: dict) -> str:
    sources = "; ".join(f"{title} <{url}>" for title, url in alert["docs"])
    return f"{alert['checks']} Threshold: {alert['threshold']} Source: {sources}"


def page_saved_searches() -> list:
    out = []
    for alert in PAGE_ALERTS:
        settings = {
            "cron_schedule": alert["cron"],
            "dispatch.earliest_time": alert["earliest"],
            "dispatch.latest_time": alert["latest"],
            "alert.digest_mode": "1",
            "alert.severity": alert["severity"],
            "alert.suppress.period": "1h",
        }
        settings.update(dict(alert.get("settings", [])))
        out.append((alert_name(alert), alert["search"], _alert_description(alert), list(settings.items())))
    return out


# Alerts page: enabled state from REST, last run from the scheduler log, and
# fired alerts from _audit, all for the alerts on the Alerts page only.
Q_ALERTS_STATUS = r"""| rest splunk_server=local count=0 /servicesNS/-/splunk_exec_health/saved/searches
| search eai:acl.app="splunk_exec_health" (title="Exec Health Alert - *" OR title="Exec Health - *")
| eval enabled=if(tostring(disabled)="0" AND tostring(is_scheduled)="1", "ENABLED", "DISABLED")
| table title, enabled, cron_schedule, next_scheduled_time
| append [ search index=_internal sourcetype=scheduler app=splunk_exec_health (savedsearch_name="Exec Health Alert - *" OR savedsearch_name="Exec Health - *")
    | stats max(_time) as last_run_epoch, latest(status) as last_status, latest(result_count) as last_result_count by savedsearch_name
    | rename savedsearch_name as title ]
| append [ search index=_audit action=alert_fired ss_app=splunk_exec_health (ss_name="Exec Health Alert - *" OR ss_name="Exec Health - *")
    | stats max(_time) as last_fired_epoch, count as fired_7d by ss_name
    | rename ss_name as title ]
| stats first(enabled) as enabled, first(cron_schedule) as cron_schedule, first(next_scheduled_time) as next_scheduled_time, max(last_run_epoch) as last_run_epoch, first(last_status) as last_status, first(last_result_count) as last_result_count, max(last_fired_epoch) as last_fired_epoch, sum(fired_7d) as fired_7d by title
| where isnotnull(enabled)
| eval last_run=if(isnull(last_run_epoch), "never", strftime(last_run_epoch, "%Y-%m-%d %H:%M:%S")), last_fired=if(isnull(last_fired_epoch), "never", strftime(last_fired_epoch, "%Y-%m-%d %H:%M:%S")), fired_7d=coalesce(fired_7d, 0)
| table title, enabled, cron_schedule, next_scheduled_time, last_run, last_status, last_result_count, last_fired, fired_7d"""

# Click-only. The reply is text returned to the page; nothing is stored and
# nothing in Splunk is changed.
Q_ALERT_AI = ai_text_ask(r'''"Role: Splunk IQ alert assistant. A Splunk IQ monitoring alert fired. Explain the most likely cause and suggest a fix that a Splunk admin applies by hand. Use only the facts. If a value is not in the facts, write not measured. Do not invent host names, indexes, or sourcetypes. When the alert is about data in the wrong index, such as main, a catch-all or last chance index such as lastchanceindex, or an index that does not exist, name each sourcetype and source and give the exact change: the index setting in the inputs.conf stanza on the forwarder, the default index of the HEC token, or a props.conf TRANSFORMS- class with a transforms.conf stanza that sets DEST_KEY = _MetaData:Index and FORMAT = the target index on the first heavy forwarder or indexer that parses the data. Say to create the target index first and to give the roles that search it access. On Splunk Cloud, say which changes are made in Splunk Web (Indexes page, HEC token settings) and which need a private app or the forwarder. For other alerts, give the Splunk setting or capacity change that addresses the cause. Nothing has been changed: do not claim that any change was made. Reply in under 450 words. Reply in sections. Start each section with a bold heading in the form **Heading:** and use: Likely cause, Suggested fix, How to confirm, Confidence. Facts: "+facts+". Do not request secrets, passwords, or HEC token values."''')

ALERTS_JS = ROOT / "appserver" / "static" / "alerts_catalog.js"


def emit_alerts_js() -> None:
    """The Alerts page's list of alerts, with doc links, generated from PAGE_ALERTS."""
    rows = [{
        "id": a["id"], "query": "alert_" + a["id"], "name": alert_name(a), "title": a["title"],
        "area": a["area"], "scope": a["scope"], "checks": a["checks"], "threshold": a["threshold"],
        "docs": [{"title": t, "url": u} for t, u in a["docs"]], "schedule": a["cron"],
        "window": a["page_earliest"], "severity": a["severity"], "agent": a.get("agent", []),
    } for a in PAGE_ALERTS]
    body = json.dumps(rows, indent=1, ensure_ascii=False)
    ALERTS_JS.write_text(
        "/* GENERATED by tools/build_dashboards.py from PAGE_ALERTS. Do not edit. */\n"
        "window.SplunkIQAlerts = " + body + ";\n", encoding="utf-8")
    print(f"wrote {ALERTS_JS.relative_to(ROOT)}")


# ---------------------------------------------------------------------------
# Result caches
# ---------------------------------------------------------------------------
# A scheduled "Exec Health Cache - ..." search runs the same SPL as the live
# panel and writes its rows to a KV Store collection, then records when it ran
# in exec_health_cache_meta. The REST handler reads that record and, when the
# cache is fresh, runs the cheap inputlookup reader instead of the live search.
# A missing, stale, or failed cache always falls back to the live search. So does
# a cache written by a different app version, so an upgrade never shows rows built
# with the old logic.
# KV Store field names cannot start with "_", so _x is stored as u_x.

CACHE_SS_PREFIX = "Exec Health Cache - "
CACHE_META = "exec_health_cache_meta"
CACHE_META_FIELDS = ["_key", "dataset", "cached_at", "rows", "covered_from", "app_version"]


def cache_collection(dataset: str) -> str:
    return f"exec_health_cache_{dataset}"


def _table_fields(spl: str) -> list:
    tables = [ln for ln in spl.strip().splitlines() if ln.startswith("| table ")]
    if not tables:
        raise SystemExit("cache producer needs a final | table")
    return [f for f in re.split(r"[,\s]+", tables[-1][len("| table "):].strip()) if f]


def _stored(field: str) -> str:
    return "u" + field if field.startswith("_") else field


def _meta_write(dataset: str, stats: str = "stats count AS rows") -> str:
    return (
        f"\n| {stats}"
        f'\n| eval _key="{dataset}", dataset="{dataset}", cached_at=now(), app_version="{APP_VERSION}"'
        f"\n| outputlookup append=true key_field=_key {CACHE_META}"
    )


def cache_producer(dataset: str, spl: str, fields: list | None = None) -> str:
    """Live SPL plus the write to the cache collection and the meta record."""
    fields = fields or _table_fields(spl)
    body = spl.strip()
    renames = [f"{f} AS {_stored(f)}" for f in fields if f.startswith("_")]
    if renames:
        body += "\n| rename " + ", ".join(renames)
    return (
        body
        + "\n| table " + ", ".join(_stored(f) for f in fields)
        + "\n| streamstats count AS cache_order"
        + f"\n| outputlookup {cache_collection(dataset)}"
        + _meta_write(dataset)
    )


def cache_reader(dataset: str, fields: list, where: str = "") -> str:
    """Cached rows in the order the producer wrote them, with the live field names."""
    renames = [f"{_stored(f)} AS {f}" for f in fields if f.startswith("_")]
    return (
        f"| inputlookup {cache_collection(dataset)}"
        + (f"\n| search {where}" if where else "")
        + "\n| sort 0 num(cache_order)"
        + ("\n| rename " + ", ".join(renames) if renames else "")
        + "\n| table " + ", ".join(fields)
    )


DQ_CORE_FIELDS = [
    "issue", "severity", "entity", "evidence", "suggested_fix", "fix_type", "proposed_config",
    "action", "tool_fwdType", "tool_conn", "tool_err_component", "tool_err_count",
]
HEARTBEAT_STATS_FIELDS = ["host", "first_bucket", "last_bucket", "typical_gap", "p95_gap", "samples"]

_DQ_CORE = dq_agent_findings_core()
assert Q_DQ_AGENT_FINDINGS.startswith(_DQ_CORE)
DQ_FINDINGS_TAIL = Q_DQ_AGENT_FINDINGS[len(_DQ_CORE):]
Q_DQ_AGENT_FINDINGS_CACHED = cache_reader("dq_findings", DQ_CORE_FIELDS) + DQ_FINDINGS_TAIL

# The cache holds the 7-day gap statistics. The newest heartbeat comes from a
# 2-hour tstats on every read, so a host that went quiet after the cache ran
# is still caught.
Q_HEARTBEAT_LEARNED_CACHED = (
    cache_reader("heartbeat", HEARTBEAT_STATS_FIELDS, "host=$host_filter$")
    + r"""
| append [
    | tstats max(_time) AS recent_beat where index=_internal host=$host_filter$ earliest=-2h latest=now by host
]
| stats max(first_bucket) AS first_bucket, max(last_bucket) AS last_bucket, max(typical_gap) AS typical_gap, max(p95_gap) AS p95_gap, max(samples) AS samples, max(recent_beat) AS recent_beat by host
| eval last_bucket=if(isnotnull(recent_beat) AND recent_beat>coalesce(last_bucket, 0), recent_beat, last_bucket)
| fillnull value=0 samples
| fields - recent_beat
"""
    + HEARTBEAT_BANDS
    + HEARTBEAT_VIEW
)

# Knowledge-object usage, one row per object per day: kind (view, app, or ss for
# a scheduled saved search), app_name, ko_name, day (local midnight epoch),
# last_epoch, views, users. Each run rescans only its own window (from
# dispatch.earliest_time), replaces those days, and keeps older days up to 92.
# A "coverage" row records the first day each run scanned, so the handler knows
# how many days of history the cache holds.
KO_USAGE_FIELDS = ["kind", "app_name", "ko_name", "day", "last_epoch", "views", "users"]
Q_KO_USAGE_BUILD = (
    r"""search index=_internal (((sourcetype=splunk_web_access OR sourcetype=splunkd_ui_access) method=GET status=200) OR (sourcetype=scheduler savedsearch_name=*))
| rex field=uri_path "/app/(?<web_app>[^/]+)/"
| rex field=uri_path "/app/(?<view_app>[^/]+)/(?<web_view>[^/?]+)$"
| eval web_view=if(match(web_view, "^("""
    + KO_UI_PAGES
    + r""")$"), null(), web_view)
| eval key=if(sourcetype="scheduler", "ss|".coalesce(app, "-")."|".savedsearch_name, mvappend(if(isnotnull(web_app) AND web_app!="-" AND web_app!="launcher", "app|".web_app."|".web_app, null()), if(isnotnull(web_view), "view|".view_app."|".web_view, null())))
| where isnotnull(key)
| eval day=relative_time(_time, "@d")
| stats max(_time) AS last_epoch, count AS views, values(user) AS users by key day
| rex field=key "^(?<kind>[^|]+)\|(?<app_name>[^|]*)\|(?<ko_name>.*)$"
| append [
    | makeresults
    | addinfo
    | eval kind="coverage", app_name="-", ko_name="-", day=relative_time(info_min_time, "@d"), views=0
]
| eval fresh=1
| inputlookup append=true """
    + cache_collection("ko_usage")
    + r"""
| eventstats max(eval(if(fresh=1 AND kind="coverage", day, null()))) AS scan_day
| where fresh=1 OR (day<scan_day AND day>=relative_time(now(), "-92d@d"))
| table """
    + ", ".join(KO_USAGE_FIELDS)
    + "\n| outputlookup "
    + cache_collection("ko_usage")
    + _meta_write("ko_usage", 'stats count AS rows, min(eval(if(kind="coverage", day, null()))) AS covered_from')
)

_KO_SINCE = r'| where day>=relative_time(now(), "-$tok_ko_window$@d")'
_KO_USAGE = "| inputlookup " + cache_collection("ko_usage")


def _ko_cached(live: str, swaps: list) -> str:
    out = live
    for old, new in swaps:
        if out.count(old) != 1:
            raise SystemExit(f"knowledge-object cache swap not found once: {old[:60]}")
        out = out.replace(old, new)
    return out


_KO_SCHED_CACHED = (
    _KO_USAGE + ' where kind="ss"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch by ko_name\n    | rename ko_name AS ss"
)
Q_KO_DASHBOARDS_CACHED = _ko_cached(Q_KO_DASHBOARDS, [(
    _KO_VIEW_HITS,
    _KO_USAGE + ' where kind="view"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch, sum(views) AS views, dc(users) AS users by app_name ko_name",
)])
Q_KO_APPS_CACHED = _ko_cached(Q_KO_APPS, [(
    _KO_APP_HITS,
    _KO_USAGE + ' where kind="app"\n    ' + _KO_SINCE
    + "\n    | stats max(last_epoch) AS last_epoch, sum(views) AS views, dc(users) AS users by app_name",
)])
Q_KO_MACROS_CACHED = _ko_cached(Q_KO_MACROS, [(_KO_SCHED, _KO_SCHED_CACHED)])
Q_KO_LOOKUPS_CACHED = _ko_cached(Q_KO_LOOKUPS, [(_KO_SCHED, _KO_SCHED_CACHED)])

# dataset -> (label, producer SPL, cron, earliest, latest)
# Each cache starts on its own minute so no two cache searches, and no shipped
# alert, start together: areas 1,6,11..; dq_findings 3,18,33,48; baseline
# 13,28,43,58; heartbeat 2; host_season 4; index_season 5; empty_hours 14;
# topo_full 9,39; ko_usage 17; ko_load 21 every 4 hours. Alerts use 7, 12, */5 and */15.
CACHES = {
    "license": ("License usage by day",
                cache_producer("license", license_by_day("earliest=-15d@d latest=@d")),
                "8 * * * *", "-15d@d", "@d"),
    "areas": ("Executive status by area", cache_producer("areas", exec_area_rollup()),
              "1-59/5 * * * *", "-15m", "now"),
    "dq_findings": ("Data quality agent findings",
                    cache_producer("dq_findings", _DQ_CORE + "\n| table " + ", ".join(DQ_CORE_FIELDS)),
                    "3-59/15 * * * *", "-24h", "now"),
    "baseline": ("Host 24-hour volume baseline",
                 cache_producer("baseline", host_baseline_core() + BASELINE_VIEW),
                 "13-59/15 * * * *", "-25h@m", "@m"),
    "heartbeat": ("Host heartbeat pattern",
                  cache_producer("heartbeat", heartbeat_learned_stats() + "\n| table " + ", ".join(HEARTBEAT_STATS_FIELDS)),
                  "2 * * * *", "-7d@h", "now"),
    "host_season": ("Host same-hour volume",
                    cache_producer("host_season", season_core("host") + HOST_SEASON_VIEW),
                    "4 * * * *", "-8d@h", "@h"),
    "index_season": ("Index same-hour volume", cache_producer("index_season", Q_INDEX_SEASON),
                     "5 * * * *", "-8d@h", "@h"),
    "empty_hours": ("Feed catalog empty hours", cache_producer("empty_hours", Q_EMPTY_HOURS),
                    "14 * * * *", "-7d@h", "@h"),
    "topo_full": ("Data topology map", cache_producer("topo_full", Q_TOPO_FULL),
                  "9,39 * * * *", "-24h", "now"),
    "ko_usage": ("Knowledge object usage", Q_KO_USAGE_BUILD, "17 * * * *", "-1d@d", "now"),
    "ko_load": ("Knowledge object load", cache_producer("ko_load", Q_KO_LOAD), "21 */4 * * *", "-7d@h", "now"),
}

CACHE_SAVED_SEARCHES = [
    (
        CACHE_SS_PREFIX + label,
        spl,
        f"Refreshes the {cache_collection(dataset)} KV Store cache so the {label.lower()} panel loads without rerunning its search. "
        "Writes only this app's own collections and never alerts. If it is disabled or late, the panel runs the live search instead.",
        [
            ("enableSched", "1"),
            ("cron_schedule", cron),
            ("dispatch.earliest_time", earliest),
            ("dispatch.latest_time", latest),
        ],
    )
    for dataset, (label, spl, cron, earliest, latest) in CACHES.items()
] + [
    (
        CACHE_SS_PREFIX + "Knowledge object usage backfill (90 days)",
        Q_KO_USAGE_BUILD,
        "Run once by hand after install to load 90 days of knowledge-object usage into the cache, so the 30- and 90-day views read the cache right away. "
        "Without it, the cache builds up one day at a time and the page uses the live search until it covers the chosen window.",
        [
            ("enableSched", "0"),
            ("dispatch.earliest_time", "-90d@d"),
            ("dispatch.latest_time", "now"),
        ],
    ),
]

CACHE_COMMON = [
    ("schedule_window", "auto"),
    ("allow_skew", "2m"),
    ("action.email", "0"),
    ("alert.track", "0"),
    ("request.ui_dispatch_view", "search"),
    ("display.general.type", "statistics"),
    ("display.page.search.tab", "statistics"),
]

# The feed catalog lives in KV Store so upgrades keep admin edits. KV Store cannot
# ship rows, so this search copies the starter rows in lookups/feed_catalog_seed.csv
# once, with a marker row (kind="marker", ignored by every panel) recording that it
# ran. It writes nothing while the marker exists. Deleting the marker brings back
# the starter rows; their fixed keys mean edited starter rows are reset, not
# duplicated.
SETUP_SS_PREFIX = "Exec Health Setup - "
SS_FEED_SEED = r"""
| inputlookup feed_catalog_seed
| eval _key=kind.":".index
| append [
    | makeresults
    | eval _key="starter_rows_added", kind="marker", index="", expected_sourcetype="", expected_state="", min_silence_minutes="", notes="Starter rows were added on ".strftime(now(), "%F").". Keep this row. If it is deleted, the starter rows come back within the hour."
    | fields - _time
]
| eval starter_done=[ | inputlookup feed_catalog where kind="marker" | stats count | eval count=if(count>0, 1, 0) | return $count ]
| where starter_done=0
| table _key, kind, index, expected_sourcetype, expected_state, min_silence_minutes, notes
| outputlookup append=true key_field=_key feed_catalog
"""

SETUP_SAVED_SEARCHES = [
    (
        SETUP_SS_PREFIX + "Add starter feed catalog rows",
        SS_FEED_SEED,
        "Copies the starter rows (an example feed and the catch-all indexes) into the feed_catalog KV Store collection once, after install. "
        "Does nothing while the marker row it writes is present, so it never changes rows an admin added or edited. Never alerts.",
        [
            ("enableSched", "1"),
            ("cron_schedule", "27 * * * *"),
            ("run_on_startup", "1"),
            ("dispatch.earliest_time", "-1m"),
            ("dispatch.latest_time", "now"),
        ],
    ),
]

CACHE_COLLECTIONS = {CACHE_META: CACHE_META_FIELDS}
CACHE_COLLECTIONS.update({
    cache_collection(dataset): (
        KO_USAGE_FIELDS if dataset == "ko_usage"
        else [_stored(f) for f in _table_fields(spl.split("\n| streamstats count AS cache_order")[0])] + ["cache_order"]
    )
    for dataset, (label, spl, cron, earliest, latest) in CACHES.items()
})


def cache_spec(dataset: str, spl: str, max_age: int, cover_param: str = "") -> dict:
    spec = {"dataset": dataset, "spl": spl.strip(), "max_age": max_age, "earliest": "-24h", "latest": "now",
            "app_version": APP_VERSION}
    if cover_param:
        spec["cover_param"] = cover_param
    return spec


def render_cache_conf() -> tuple:
    """collections.conf and transforms.conf blocks for every cache collection."""
    coll, trans = [], []
    for name, fields in CACHE_COLLECTIONS.items():
        coll.append(f"\n[{name}]\nenforceTypes = false\nreplicate = false")
        trans.append(
            f"\n[{name}]\nexternal_type = kvstore\ncollection = {name}\nfields_list = {', '.join(fields)}"
            "\ncase_sensitive_match = false"
        )
    return "\n".join(coll) + "\n", "\n".join(trans) + "\n"


def emit_catalog() -> None:
    """Named searches the HTML pages may run. The REST handler only ever runs a
    name from this file, never SPL from the browser, and only the entries marked
    write=True can be triggered by a click."""

    def entry(spl: str, earliest: str = "-24h", latest: str = "now", params: list | None = None,
              count: int = 200, timeout: int = 90, write: bool = False, cache: dict | None = None) -> dict:
        out = {"spl": spl.strip(), "earliest": earliest, "latest": latest,
               "params": params or [], "count": count, "timeout": timeout, "write": write}
        if cache:
            out["cache"] = cache
        return out

    asked = Q_DQ_AGENT_FINDINGS + "\n" + Q_DQ_AGENT_ASK
    QUEUE_RENAME = "\n| rename _finding_id AS finding_ref, _ai_brief AS ai_brief_text"
    gate = ["tok_ask", "tok_cell", "tok_row_status", "tok_finding_id"]
    catalog = {
        "areas": entry(exec_area_rollup(), "-15m", "now", count=20,
                       cache=cache_spec("areas", cache_reader("areas", _table_fields(exec_area_rollup())), 900)),
        "license_daily": entry(Q_LICENSE_DAILY, "-15d@d", "@d", count=30,
                               cache=cache_spec("license", Q_LICENSE_DAILY_CACHED, 3900)),
        "live": entry(Q_LIVE, "-15m", "now", count=5),
        "live_by_index": entry(Q_LIVE_BY_INDEX, "-15m", "now", count=50, timeout=120),
        "indexed_by_index": entry(Q_INDEXED_BY_INDEX, "-4h", "now", count=50, timeout=120),
        "agent_counts": entry(Q_DQ_AGENT_FINDINGS + "\n" + EXEC_AGENT_COUNTS, "-24h", "now", count=5, timeout=120,
                              cache=cache_spec("dq_findings", Q_DQ_AGENT_FINDINGS_CACHED + "\n" + EXEC_AGENT_COUNTS, 1800)),
        "top_indexes": entry(Q_TOP_INDEXES, "-7d@d", "@d", count=12,
                             cache=cache_spec("license", Q_TOP_INDEXES_CACHED, 3900)),
        "state_counts": entry(Q_STATE_COUNTS, "-24h", "now", ["host_filter"], count=10),
        "phone_home": entry(Q_PHONE_HOME, "-24h", "now", ["host_filter"], count=300),
        "heartbeat_strips": entry(Q_HEARTBEAT_STRIPS, "-24h", "now", ["host_filter"], count=12, timeout=120),
        "heartbeat_learned": entry(Q_HEARTBEAT_LEARNED, "-7d@h", "now", ["host_filter"], count=300, timeout=120,
                                   cache=cache_spec("heartbeat", Q_HEARTBEAT_LEARNED_CACHED, 7800)),
        "host_season": entry(Q_HOST_SEASON, "-8d@h", "@h", ["host_filter"], count=300, timeout=120,
                             cache=cache_spec("host_season", cache_reader("host_season", _table_fields(HOST_SEASON_VIEW), "host=$host_filter$"), 3900)),
        "index_season": entry(Q_INDEX_SEASON, "-8d@h", "@h", count=100, timeout=120,
                              cache=cache_spec("index_season", cache_reader("index_season", _table_fields(Q_INDEX_SEASON)), 3900)),
        "latency": entry(Q_LATENCY, "-15m@m", "now", ["host_filter"], count=300),
        "baseline": entry(Q_BASELINE_ALL, "-25h@m", "@m", ["host_filter"], count=300, timeout=120,
                          cache=cache_spec("baseline", cache_reader("baseline", _table_fields(BASELINE_VIEW), "host=$host_filter$"), 1200)),
        "features": entry(Q_HEALTH_FEATURES, "-15m", "now", count=100),
        "introspection": entry(Q_INTROSPECTION, "-4h", "now", count=100),
        "ingest_actions": entry(Q_INGEST_ACTIONS, "-4h", "now", count=300),
        "hec_state": entry(Q_HEC_STATE, "-2h@m", "-1m@m", count=100, timeout=120),
        "hec_time": entry(Q_HEC_TIMECHART, "-4h", "now", count=400),
        "hec_totals": entry(Q_HEC_TOTALS, "-4h", "now", count=5),
        "hec_handler": entry(Q_HEC_HANDLER, "-4h", "now", count=50),
        "hec_errors": entry(Q_HEC_ERRORS, "-4h", "now", count=100),
        "hec_input_errors": entry(Q_HEC_INPUT_ERRORS, "-4h", "now", count=100),
        "hec_flow": entry(Q_HEC_FLOW, "-4h", "now", count=80),
        "hec_conf_load": entry(Q_HEC_CONF_LOAD, "-7d@d", "now", count=200),
        "parse_linebreak": entry(Q_PARSE_LINEBREAK, "-24h", "now", count=100),
        "parse_time": entry(Q_PARSE_TIME, "-24h", "now", count=50),
        "feed_catalog": entry(Q_FEED_CATALOG, "-30d@d", "now", count=500, timeout=120),
        "empty_hours": entry(Q_EMPTY_HOURS, "-7d@h", "@h", count=100, timeout=120,
                             cache=cache_spec("empty_hours", cache_reader("empty_hours", _table_fields(Q_EMPTY_HOURS)), 3900)),
        "quarantine_daily": entry(Q_QUARANTINE_DAILY, "-7d@d", "now", count=200, timeout=120),
        "quarantine_rows": entry(Q_QUARANTINE_ROWS, "-7d@d", "now", count=200, timeout=120),
        "sc4s_time": entry(Q_SC4S_TIME, "-4h", "now", count=400),
        "sc4s_hosts": entry(Q_SC4S_HOSTS, "-4h", "now", count=100),
        "sc4s_paths": entry(Q_SC4S_PATHS, "-24h", "now", count=300, timeout=150),
        "sc4s_errors": entry(Q_SC4S_ERRORS, "-4h", "now", count=100),
        "edge_summary": entry(Q_EDGE_SUMMARY, "-4h", "now", count=5),
        "edge_tp": entry(Q_EDGE_THROUGHPUT, "-4h", "now", count=100),
        "edge_queue": entry(Q_EDGE_QUEUE, "-4h", "now", count=100),
        "edge_logs": entry(Q_EDGE_LOGS, "-4h", "now", count=100),
        "indexed": entry(Q_INDEXED_COMPARE, "-4h", "now", count=300),
        "topo_paths": entry(Q_TOPO_PATHS, "-4h", "now", count=100, timeout=120),
        "topo_overview": entry(Q_TOPO_OVERVIEW, "-24h", "now", count=740, timeout=120),
        "topo_full": entry(Q_TOPO_FULL, "-24h", "now", count=20000, timeout=150,
                           cache=cache_spec("topo_full", cache_reader("topo_full", _table_fields(Q_TOPO_FULL)), 3600)),
        "topo_focus_trend": entry(Q_TOPO_FOCUS_TREND, "-25h@m", "@m", ["tok_topo_environment", "tok_topo_ingest", "tok_topo_family", "tok_topo_endpoint", "tok_topo_index"], count=200, timeout=120),
        "heal_runs": entry(Q_HEAL_RUNS, "-24h", "now", ["tok_heal_window"], count=5000, timeout=120),
        "ko_app_names": entry(Q_KO_APP_NAMES, "-1m", "now", count=500, timeout=60),
        "ko_required": entry("| inputlookup exec_health_ko_required | table match, pattern, reason", "0", "now", count=500, timeout=30),
        "ko_dashboards": entry(Q_KO_DASHBOARDS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                               cache=cache_spec("ko_usage", Q_KO_DASHBOARDS_CACHED, 7800, "tok_ko_window")),
        "ko_apps": entry(Q_KO_APPS, "-30d", "now", ["tok_ko_window"], count=500, timeout=120,
                         cache=cache_spec("ko_usage", Q_KO_APPS_CACHED, 7800, "tok_ko_window")),
        "ko_macros": entry(Q_KO_MACROS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                           cache=cache_spec("ko_usage", Q_KO_MACROS_CACHED, 7800, "tok_ko_window")),
        "ko_lookups": entry(Q_KO_LOOKUPS, "-30d", "now", ["tok_ko_window"], count=4000, timeout=150,
                            cache=cache_spec("ko_usage", Q_KO_LOOKUPS_CACHED, 7800, "tok_ko_window")),
        "tcpin": entry(Q_TCPIN_PATHS, "-4h", "now", count=80),
        "topo_src_stats": entry(Q_TOPO_SRC_STATS, "-4h", "now", ["tok_data_source"], count=5),
        "topo_src_trend": entry(Q_TOPO_SRC_TREND, "-25h@m", "@m", ["tok_data_source"], count=120),
        "topo_src_outliers": entry(Q_TOPO_SRC_OUTLIERS, "-25h@m", "@m", ["tok_data_source"], count=50),
        "agent_queue": entry(asked + "\n" + Q_DQ_QUEUE_VIEW + QUEUE_RENAME, "-24h", "now", gate, count=100, timeout=120,
                             cache=cache_spec("dq_findings", Q_DQ_AGENT_FINDINGS_CACHED + "\n" + Q_DQ_AGENT_ASK + "\n" + Q_DQ_QUEUE_VIEW + QUEUE_RENAME, 1800)),
        "agent_sample": entry(Q_DQ_SAMPLE_LOOKUP, "0", "now", ["tok_fix_type", "tok_entity"], count=20, timeout=30),
        "agent_replies": entry(Q_DQ_AI_REPLIES, "0", "now", ["tok_finding_id", "tok_ai_ask"], count=5),
        "agent_list": entry(Q_DQ_AI_LIST, "0", "now", ["tok_ai_list"], count=100),
        "agent_recorded": entry(Q_DQ_RECORDED_READ, "0", "now", ["tok_finding_id", "tok_cell", "tok_row_status"], count=5),
        "decide": entry(Q_DQ_SAVE_DECISION, "0", "now", ["tok_finding_id", "tok_cell", "tok_row_status"], count=5, timeout=60, write=True),
        "ask": entry(Q_DQ_AI_ASK_WRITE, "0", "now", ["tok_ai_ask", "tok_cell", "tok_finding_id", "tok_entity", "tok_issue", "tok_ai_brief"], count=5, timeout=150, write=True),
        "ticket": entry(Q_DQ_AI_TICKET, "0", "now", ["tok_ai_ask", "tok_finding_id", "tok_entity", "tok_issue", "tok_ai_brief"], count=5, timeout=150, write=True),
        "ai_current": entry(Q_DQ_AI_CONN_TEST, "0", "now", count=5),
        "ai_providers": entry("| inputlookup dq_agent_ai_providers | table provider, provider_label, default_endpoint, notes", "0", "now", count=20),
        "ai_models": entry(Q_DQ_AI_MODELS, "0", "now", ["tok_cfg_provider"], count=50),
        # tok_cfg_key is read by bin/healthdash.py and stored in storage/passwords; it is
        # never a search parameter. tools/validate_keys.py fails if it comes back.
        "save_config": entry(Q_DQ_AI_SAVE_CONFIG, "0", "now", ["tok_cfg_save", "tok_cfg_provider", "tok_cfg_model"], count=5, timeout=60, write=True),
        "conn_test": entry(Q_DQ_AI_CONN_WRITE, "0", "now", ["tok_cfg_save", "tok_cfg_provider", "tok_cfg_model"], count=5, timeout=150, write=True),
        "ko_load": entry(Q_KO_LOAD, "-7d@h", "now", count=500, timeout=300,
                         cache=cache_spec("ko_load", cache_reader("ko_load", _table_fields(Q_KO_LOAD)), 16200)),
        "ko_cleanup": entry(Q_KO_CLEANUP, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
        "ko_classify": entry(Q_KO_CLASSIFY, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
        "alerts_status": entry(Q_ALERTS_STATUS, "-7d", "now", count=100, timeout=120),
        "alert_ai": entry(Q_ALERT_AI, "0", "now", ["tok_ai_brief"], count=5, timeout=150, write=True),
    }
    # One read-only search per Alerts page alert: the same SPL the saved search runs.
    for alert in PAGE_ALERTS:
        # The digest is the agent queue itself, so the page reads the agent's own cache when it is fresh.
        cached = (cache_spec("dq_findings", Q_DQ_AGENT_FINDINGS_CACHED + SS_AGENT_DIGEST[len(Q_DQ_AGENT_FINDINGS):], 1800)
                  if alert["id"] == "agent_digest" else None)
        catalog["alert_" + alert["id"]] = entry(alert["search"], alert["page_earliest"], "now", count=200, timeout=120, cache=cached)
    import re as _re
    for name, item in catalog.items():
        used = set(_re.findall(r"\$([a-z_]+)\$", item["spl"]))
        declared = set(item["params"])
        if used != declared:
            raise SystemExit(f"catalog {name}: tokens {sorted(used)} != params {sorted(declared)}")
        if "cache" in item:
            cached = set(_re.findall(r"\$([a-z_]+)\$", item["cache"]["spl"]))
            if not cached <= declared:
                raise SystemExit(f"catalog {name}: cache tokens {sorted(cached - declared)} not in params")
            if item["cache"].get("cover_param", "") not in declared | {""}:
                raise SystemExit(f"catalog {name}: cover_param is not a param")
    path = ROOT / "default" / "health_queries.json"
    path.write_text(json.dumps(catalog, indent=1), encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


CACHE_BEGIN = "# BEGIN result caches (generated by tools/build_dashboards.py)"
CACHE_END = "# END result caches"


def emit_cache_conf() -> None:
    coll, trans = render_cache_conf()
    notes = {
        "collections.conf": "# Cached panel results written by the Exec Health Cache searches. Not replicated to\n"
                            "# indexers; only the search head reads them. Safe to empty: the next run refills them.\n",
        "transforms.conf": "",
    }
    for filename, block in (("collections.conf", coll), ("transforms.conf", trans)):
        path = ROOT / "default" / filename
        head, tail = path.read_text(encoding="utf-8"), ""
        if CACHE_BEGIN in head:
            if CACHE_END in head:
                tail = head[head.index(CACHE_END) + len(CACHE_END):].lstrip("\n")
            head = head[:head.index(CACHE_BEGIN)]
        path.write_text(
            head.rstrip("\n") + "\n\n" + CACHE_BEGIN + "\n" + notes[filename] + block.lstrip("\n")
            + CACHE_END + "\n" + tail,
            encoding="utf-8",
        )
        print(f"wrote {path.relative_to(ROOT)}")


def emit_searches() -> None:
    """Everything that carries SPL: savedsearches.conf, the cache conf blocks, and the
    page catalog. Use this instead of main() when the views do not change."""
    SAVEDSEARCHES.write_text(render_savedsearches(), encoding="utf-8")
    print(f"wrote {SAVEDSEARCHES.relative_to(ROOT)}")
    emit_cache_conf()
    emit_catalog()
    emit_alerts_js()


def main() -> None:
    VIEWS.mkdir(parents=True, exist_ok=True)
    SAVEDSEARCHES.write_text(render_savedsearches(), encoding="utf-8")
    print(f"wrote {SAVEDSEARCHES.relative_to(ROOT)}")
    pages = [
        ("executive_overview.xml", "Executive Overview", "executive.html"),
        ("host_heartbeat.xml", "Host Heartbeat & Instance Health", "host.html"),
        ("hec_performance.xml", "HEC Token Performance", "hec.html"),
        ("sc4s_edge.xml", "SC4S Syslog & Edge/Ingest Processors", "sc4s.html"),
        ("data_topology.xml", "Data Topology", "topology.html"),
        ("knowledge_objects.xml", "Knowledge Objects", "knowledge.html"),
        ("data_quality_agent.xml", "Splunk IQ Data Quality Agent", "agent.html"),
        ("health_reports.xml", "Reports", "reports.html"),
        ("health_alerts.xml", "Alerts", "alerts.html"),
        ("ai_provider_setup.xml", "AI Provider Setup", "setup.html"),
        ("readme.xml", "README", "readme.html"),
        ("about.xml", "About", "about.html"),
    ]
    for filename, label, template in pages:
        path = VIEWS / filename
        xml_text = (
            '<view template="splunk_exec_health:/static/' + template + '" type="html" '
            'isDashboard="true" isVisible="true">\n'
            '  <label>' + xml_escape(label) + '</label>\n'
            '</view>\n'
        )
        path.write_text(xml_text, encoding="utf-8")
        ET.fromstring(xml_text)
        print(f"wrote {path.relative_to(ROOT)}")
    emit_cache_conf()
    emit_catalog()
    emit_alerts_js()


if __name__ == "__main__":
    main()
