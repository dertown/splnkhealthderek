# Splunk IQ

HTML dashboard app for an executive traffic-light view of Splunk ingestion, host heartbeat, HEC tokens, SC4S syslog, and Edge / Ingest Processors. Built for **Splunk Cloud Platform** (Victoria Experience) and Splunk Enterprise.

Baselines are **statistical**, not static GB thresholds. Daily license volume is compared to a 7-day moving average. Per-host volume uses `streamstats` mean and standard deviation. The scheduled ingestion alert uses Splunk’s built-in `predict` command so weekend and after-hours cycles are expected rather than treated as incidents.

The installable package folder name (app id) is `splunk_exec_health`. The visible name is **Splunk IQ**.

Inside the app, **Help → README** is the operator guide and **Help → About** is version, license, and Cloud compatibility. Each panel title has a **?** that explains what that panel shows.

## What you get

| View | Purpose |
| --- | --- |
| **Executive Overview** | The summary page, in three questions. Is everything healthy: a verdict names the worst area, a bar counts areas by status, and area cards (worst first, each with a status word and shape as well as a colour) open their dashboards with the reason under them. Open agent findings are counted and do not change the color. Is data flowing at the usual rate: GB/day vs the 7-day average and a pie of the top indexes. Is each index behaving as usual: the last hour versus that hour's usual level, and empty hours as bars for indexes marked active |
| **Host Heartbeat & Instance Health** | A verdict, a bar of hosts by state (down, heartbeat but no data, heartbeat low, delayed, healthy), and heartbeat strips for the 12 quietest hosts (one bar per 15 minutes over 24 hours: tall green normal, short amber low, thin red silent). A worst-first host list says in plain words what each state means; click a host to focus on it. Underneath: fleet-wide liveness: last indexed data vs last `_internal` heartbeat, each host's own heartbeat gap once it has a day of history, ingestion latency, the 24-hour 2σ baseline, and the last hour versus that same hour on earlier days. Also splunkd health, CPU/memory, and blocked queues. Self-heal lists the app's Exec Health searches that are off or missed a run, and after a confirmed click turns them on and re-runs the newest missed check |
| **HEC Token Performance** | A verdict and a worst-first token board (Silent, Quiet, Sending, with now and usual events per second and what each means). Events per HEC token, 1-hour rolling window, flag if a ~100 eps token sits at 0 for 5+ minutes. Handler errors list the client, token, index, and sourcetype. A flow shows client → HEC token → index, with the sourcetype on the index step. Also lists HEC token configuration load failures, line-breaking truncation, and timestamp parse warnings |
| **SC4S Syslog & Edge/Ingest Processors** | Opens with a check that syslog really is syslog: every host and sourcetype that looks like syslog is compared with the ingestion path Data Topology gives it. A source read from a file, or sent by a forwarder (UF, HF), is flagged Not syslog; SC4S, a syslog port, HEC, and Edge Processor are accepted. Each Not syslog or Unclear row has an **Ignore** button that moves it out of Needs a look and out of the verdict; the **Ignored** view lists them with a **Restore** button. Ignored sources are remembered in your browser only, and nothing is written to Splunk. The volume panels below count only data that did not come from a file. Then events per syslog source, SC4S errors, Edge Processor in vs out with a verdict, filter efficiency, dropped / queue metrics, and blocked queues |
| **Knowledge Objects** | A verdict (how many objects look unused), one stacked bar per kind of object (in use, required, disabled, unused; click a colour to list only those), then a simple inventory of dashboards, apps, macros, and lookup files on this search head. App names fill the filter as soon as the page opens; tick the apps you want to view. Ask AI to clean up sends unused counts to the saved AI provider for disable suggestions and an estimated search-head savings range (estimates, not measurements). Disable turns off a dashboard, app, or macro after you confirm. Lookup files cannot be disabled |
| **Data Topology** | The page is in four questions: where does my data come from and go (the map, always first, then counts and a line naming anything that needs a look), what flows through my selection, am I getting the feeds I expect (a verdict, a bar by state you can click, then the table), and is unexpected data landing in a catch-all. The map opens as a summary: site (a shared domain, or an IPv4 /16) → ingestion path → sourcetype family → index. The busiest eight of each are named, and the rest is one Other node whose count still includes that tail. Hover a node to light its path through the map. Click a site, path, family, or index to open the hosts and sourcetypes inside it. Windows stays one family on the summary. Opening it lists the sourcetypes in the index; WinEventLog and XmlWinEventLog are split by the event-log channel in the source. Click Overview to return. Feeds you expect are the `feed_catalog` lookup, kept in KV Store (see [Edit the feed list and HEC token names](#edit-the-feed-list-and-hec-token-names)): gone quiet, wrong sourcetype, and sources new this week. A catch-all index is any row whose state is catchall. The starting names are quarantine, lastchance, and main. Delete the ones this stack does not use. Click a host for its first/latest event and its own 24h trend (liveness stays on Host Heartbeat) |
| **Data Quality Agent** | **Fix.** One work queue of what is wrong right now, built from the health tiles and learned ingest bounds (instance features, silent hosts, each host's heartbeat gap, same-hour ingest, search CPU, HEC, SC4S, Edge). Select a problem to see the evidence, an AI suggested fix, a sample config and how to check it, and, when the suggestion is to open a Splunk support ticket, a ticket you can copy. A human must click Approve or Dismiss before anything is recorded. Nothing is applied, and no ticket is filed |
| **Alerts** | **Be told.** 23 alerts, each one saved search that ships turned off. Grouped by area, a card with findings right now is tinted red (error or severe alerts) or amber (warning alerts) and says how many findings and what they affect, with a banner at the top that links to each one. Each says what it checks and when it fires, shows whether it is on, when it last ran and fired, turns on or off with one button (**Turn on all alerts** does the rest at once, except the digest), runs live with Check now, and asks the AI for a cause and fix. Alerts and the agent run the same checks; see [Alerts and the agent](#alerts-and-the-agent) |
| **Reports** | Timestamped HTML report: one compilation of the statistics collected across the health pages, or a targeted report for a single dashboard, including Knowledge objects. Tick apps to limit that section. Indexed events are listed by the index being written, with events per second, hosts, and sourcetypes |
| **AI Provider Setup** | Set AI provider, model, and key in the UI, then SAVE to the search-head config lookup |

Every alert is a saved search and **ships disabled**. The Alerts page lists all of them (see [Alerts page](#alerts-page)).

The app does not use cluster-manager REST, SHC captain REST, modular inputs, `indexes.conf`, or MLTK. It ships one Python search command, `bin/splunkiqai.py` (standard library only), that calls the AI provider from the search head. `app.manifest` targets search heads only. Because of that command, Splunk Cloud vetting may report a manual check; run AppInspect and review it before self-service install.

## Data sources

| Signal | Index / endpoint | Access method |
| --- | --- | --- |
| Event volume, last data per host | event indexes (`index=*` via macro `exec_health_idx`) | `tstats` |
| Internal heartbeat | `_internal` | `tstats latest(_time)` |
| GB/day | `_internal` `license_usage.log` `type=Usage` | event search (already aggregated) |
| Instance feature health | `_internal` `health.log` `component=PeriodicHealthReporter` (`feature`, `color`) | event search |
| Ingestion path | `_internal` `metrics.log` `tcpin_connections` / `udpin_connections`; `_internal` and `_audit` hosts; `_dsclient` (`data.hostname`, `data.instanceName`, `data.ip`, `data.dns`, `data.uname`), `_dsappevent` (`data.appName`, `data.serverClassName`), `_dsphonehome` (`data.connectionId`); every `_ds*` event also gives the client name and IP through `data.connectionId` | event search (`_dsclient` and `_dsappevent` over 30 days, `_dsphonehome` over 4 hours) |
| Search head load | `_introspection` `sourcetype=splunk_resource_usage` | event search |
| HEC throughput | `_introspection` `sourcetype=http_event_collector_metrics` `data.series=http_event_collector_token` | event search |
| HEC request failures | `_internal` `component=HttpInputDataHandler` (`token name=`) | event search |
| Edge Processor | `_metrics` (`processor_events_in_total` and related counters) | `mstats rate_sum` |
| SC4S / syslog | macros `exec_health_idx` / `exec_health_sc4s_idx` | `tstats`, then an event search over only the indexes and sourcetypes where `tstats` found SC4S data |
| Knowledge objects | REST `data/ui/views`, `apps/local`, `admin/macros`, `data/lookup-table-files`; last used from `_internal` UI access and `sourcetype=scheduler` | `rest` + event search |

The viewing role needs search access to `_internal`, `_audit`, and `_introspection` (HEC per-token metrics live in `_introspection`). The ingestion-path map also reads `_dsphonehome`, `_dsclient`, and `_dsappevent`, which exist on Splunk Enterprise 9.2+ deployment servers; if they are absent, the map still works and simply has no deployment-client evidence. Add `_metrics` if you use Edge Processor. On Splunk Cloud, `sc_admin` has this by default; grant those indexes to other roles that should open the app.

### How the ingestion path is chosen

Each host and sourcetype takes the first rung that has evidence. Empty `_ds*` indexes, or no access to `_internal`, simply skip a rung; nothing errors.

| Order | Ingestion path | Evidence |
| --- | --- | --- |
| 1 | Summary (stash) | `stash` sourcetype: results written by summary indexing, not a data input |
| 2 | NetFlow / IPFIX, SC4S, Edge Processor | Sourcetype |
| 3 | Syslog | UDP listener source, or a syslog sourcetype that is not a file and has no forwarder evidence |
| 4 | HEC | `httpevent` or `kube:container` sourcetype, or source starting `http:<token>` or naming a Firehose stream |
| 5 | API / modular input | Source of the form `<input>://<stanza>` (for example `rest://`, `okta_identity_cloud://`, `dbmon-tail://`, `s3://`) or an `https://` URL, or a known SaaS or cloud product (Microsoft 365, Azure, AWS, Google Cloud, Okta, CrowdStrike, GitHub, ServiceNow, and similar) whose source is not a file |
| 6 | Scripted / modular input | Sourcetype `script`, a source path under an app's `bin/` that the host runs, or a source that names an app or script the host runs (`splunkd` `ExecProcessor` launches, collected over 24 hours). The last is a name match and is a best guess |
| 7 | HF, UF (confirmed) | `metrics.log` `tcpin_connections` handshake (`fwdType`), matched on `hostname`, `sourceHost`, or `sourceIp` |
| 8 | UF (confirmed) | Deployment server client: `_dsclient`, `_dsappevent`, or `_dsphonehome` |
| 9 | Local input | File or agent source on a host whose `_internal` shows Splunk-Enterprise-only logs (web, KV store, scheduler, license) |
| 10 | UF (inferred) | File or agent source (`/var/...`, `WinEventLog`, `Perfmon`, `journald`, `*nix` scripts) with no handshake and no deployment-server record |
| 11 | Other TCP, Other | Anything left |

Confirmed paths come from a forwarder or deployment server naming the host. Inferred paths are a best guess from what the data looks like, and are labelled that way on the map. A syslog-named sourcetype on a file is never counted as network syslog.

## Dist / download

The installable Cloud package lives in [`dist/`](dist/). GitHub keeps `latest.spl` plus the **last two versions**:

- **[latest.spl](https://github.com/dertown/splnkhealthderek/raw/main/dist/latest.spl)** — always the current build
- **[splunk_exec_health-1.7.114.spl](https://github.com/dertown/splnkhealthderek/raw/main/dist/splunk_exec_health-1.7.114.spl)** — 1.7.114
- **[splunk_exec_health-1.7.106.spl](https://github.com/dertown/splnkhealthderek/raw/main/dist/splunk_exec_health-1.7.106.spl)** — previous

Browse the folder: https://github.com/dertown/splnkhealthderek/tree/main/dist

## Install

### Splunk Cloud

Use the packaged `.spl` (search-head only, no `local/`, no `tools/`, no `.git`):

1. Sign in as **sc_admin**.
2. **Apps → Manage apps → Install app from file**.
3. Upload `dist/latest.spl` (or `dist/splunk_exec_health-1.7.114.spl`).
4. Splunk Cloud runs AppInspect automatically. The report must show 0 failures, 0 errors, and 0 manual checks for self-service install.
5. Open **Splunk IQ** from the app menu.

If AppInspect returns manual checks, install via Splunk Support / ACS instead, or rebuild from this repo (the Cloud package already excludes the dashboard generator).

Grant the viewing role:

- Indexes: `_internal`, `_introspection`, and `_metrics` if Edge panels should run
- Capabilities: `search`, `rest_properties_get` (standard for power / sc_admin)
- To save the AI provider key or use the AI provider: `list_storage_passwords` (sc_admin and admin have it). See [Optional AI provider](#optional-ai-provider).

Both index macros default to `*`, and that is safe on Cloud: `exec_health_idx` feeds only `tstats`, and the SC4S error search reads raw events only where `tstats` found SC4S data. Override them only if your role must not see some indexes, or to exclude indexes from every panel.

### Roles and capabilities

Every page runs its searches as the signed-in user through the REST endpoint `/data/healthdash`, so Splunk's own index access and object permissions apply. The app adds no role and no capability. `metadata/default.meta` sets who may change the app's objects:

| What | Who (default.meta) | Also needs |
| --- | --- | --- |
| Open the pages and read every panel | everyone (`read : [ * ]`) | `search`, `rest_properties_get`, and read access to `_internal`, `_introspection` and `_metrics` |
| Edit or share this app's views, saved searches, macros, lookups, transforms, KV Store collections and every other shipped object | `admin`, `sc_admin` | — |
| Edit the feed list and HEC token names (`exec_health_feed_catalog`, `exec_health_hec_token_map`) | write: `admin`, `sc_admin` | — |
| Record APPROVE / DISMISS (`dq_agent_approvals`) and AI suggestions (`dq_agent_ai_suggestions`) | write: `admin`, `sc_admin` | — |
| See or change the AI provider settings (`dq_agent_ai_config`) | `admin`, `sc_admin` only | — |
| Run `splunkiqai` (AI connection test, ASK, ticket, cleanup advice) | `admin`, `sc_admin` only | `list_storage_passwords` |
| Save or read the AI provider key (`storage/passwords`, realm `splunk_exec_health_ai`) | `admin`, `sc_admin` only | `list_storage_passwords` |
| Self-heal on Host Heartbeat (enable and run this app's cache and setup searches) | write on saved searches: `admin`, `sc_admin` | `schedule_search` |
| Disable a dashboard, macro or app from Knowledge objects | write on that object in its own app | to disable an app, a role that can manage apps (`admin` or `sc_admin`) |

Other roles, `power` included, can still save private searches and dashboards in this app, but cannot change or share its objects. To let another role use a feature, add the role to the matching stanza in `metadata/local.meta`, not `default.meta`, so an upgrade keeps it. For example, to let `power` edit the app's dashboards again:

```
[views]
access = read : [ * ], write : [ admin, power, sc_admin ]
```

The handler logs every click that writes (`act <name> by=<user>`), every self-heal apply (`heal apply`), every alert turned on or off (`alert switch`) and every knowledge-object disable (`ko disable`) to `splunkd.log`. It never logs search values or the AI key. Find them with:

```
index=_internal sourcetype=splunkd "healthdash"
```

### Splunk Enterprise

1. Copy this directory to `$SPLUNK_HOME/etc/apps/splunk_exec_health` (or install the `.spl`).
2. Restart Splunk, or reload the app from **Manage apps**.
3. Open **Splunk IQ** from the app menu.

## Enable alerts

Health alerts ship with `enableSched = 0` and **no email action**. That is intentional: this app must not send mail until you decide it should. The Alerts page can turn an alert on for you, but that only starts its schedule; it never adds an email or other action. The **Exec Health Cache - …** searches are the exception: they ship scheduled because they only refresh this app's KV Store caches and never alert (see [Result caches](#result-caches-large-estates)). So does **Exec Health Setup - Add starter feed catalog rows**, which fills the feed list once after install and then writes nothing (see [Edit the feed list and HEC token names](#edit-the-feed-list-and-hec-token-names)).

1. **Settings > Searches, reports, and alerts** (filter to this app).
2. Enable the core alerts after you have confirmed the searches return expected rows on your stack. Self-heal does not turn alerts on; that stays your decision.
3. Add an email (or Slack) action **in Splunk Web**. On Cloud, use Splunk’s email settings / allowed notification add-ons.

### Self-heal (Host Heartbeat)

Self-heal looks after the searches this app ships turned on: the **Exec Health Cache - …** searches the pages read from, and **Exec Health Setup - Add starter feed catalog rows**. If one of them is disabled or skips its runs, its panels fall back to slower live searches. **Check** lists them. For each one it shows whether the search is disabled or unscheduled, and how many scheduled runs in the look-back (1, 6 or 24 hours) did not happen. **Heal now** appears only when Check finds something to do. After you confirm it, the heal:

- turns on each disabled or unscheduled cache or setup search (`enableSched`), and
- runs each search that missed a run once, now, so its cache is fresh again. These searches have no alert actions.

The **Exec Health - …** alerts are never touched. They ship off so this app cannot email or page until you decide, and heal does not turn them on or run them. Neither does it touch the hand-run 90-day backfill. It never changes the search text or the schedule, never touches other saved searches, never deletes anything, and runs each search at most once per apply. Each apply writes a `heal apply` line to Splunk's internal log. The signed-in user needs write access to saved searches in this app, which `metadata/default.meta` grants to the admin and sc_admin roles.


Do not put SMTP passwords, Slack webhook URLs, API tokens, or HEC token **secrets** in `default/` or `local/` of this app. Notification credentials belong in Splunk’s alert-action / email configuration, not in source control.

## Alerts page

**Alerts** (view `health_alerts`, under **Fix and Be Told**) lists every alert this app ships: 23, in eight areas. Each is one saved search that ships with `enableSched = 0` and no email action. Open a card to see what it checks, when it fires, who set each threshold (Splunk or this app), its documentation, and when it last ran and fired. **Check now** runs the same search live; **Ask AI: cause and fix** explains a result. Use **Show** and **Find** to narrow the list.

**Turn on / Turn off.** The button inside each card, and **Turn on all alerts** at the top, start or stop an alert's schedule after a confirm. This is the only thing the page writes to Splunk. The handler (`POST healthdash/alert`) accepts only the names of the alerts in `default/savedsearches.conf` (the searches that set `alert.severity`), sets `is_scheduled` (and enables the search if it was disabled), and never changes an alert action, schedule or search text, so turning one on sends nothing until you add an action in Splunk Web. **Turn on all alerts** skips the digest, which repeats the others. It needs a role that can edit this app's saved searches (admin or sc_admin by default). The change is logged as `alert switch` in `splunkd.log`.

The alerts were compared with the Splunk Cloud **Cloud Monitoring Console (CMC)** preconfigured alerts ([Use the Alerts dashboard](https://help.splunk.com/en/splunk-cloud-platform/administer/admin-manual/10.8/monitor-your-splunk-cloud-platform-deployment/use-the-alerts-dashboard)): HEC 503 errors, bucket size and range, cache activity transfer, Universal and Heavy forwarder end of support, high-memory searches, TLS and mTLS faults, blocked indexer queues, ingest volume, new data in `lastchanceindex`, quarantined CSV lookups, S3 scan volume, skipped searches, storage capacity, SVC utilization, and missing forwarders. Only three overlap, and they are kept on request: missing forwarders, saturated event-processing queues, and skipped search percentage. The Monitoring Console platform alerts for memory, disk, indexer processor, search peers, licensing, and data in the catch-all index are not here, because the Monitoring Console already ships them.

| Area | Alerts | Built from |
| --- | --- | --- |
| Summary | Executive overview shows a RED area (the roll-up) · Open Data Quality Agent findings (one digest) | Executive overview, Data Quality Agent |
| Ingestion volume | Ingestion below the predicted lower bound · Index volume below its usual for this hour · Expected index received no events in the last full hour | Executive overview, Data Topology feed catalog |
| Feeds you expect | Expected feed gone quiet or missing · Expected feed arriving with the wrong sourcetype | Data Topology feed catalog |
| Hosts and forwarders | Host silent, down, or off its usual pattern · Host volume far below its own last 24 hours · Ingestion latency high or clock ahead · Missing forwarders (kept on request) | Host Heartbeat & Instance Health; the Monitoring Console Forwarders reference |
| Index and data onboarding | Data landing in the default index (main) · Events sent to an index that does not exist · Event-processing issues (line breaking, timestamps, line merging) | Splunk documentation on default indexes and `indexes.conf`; Monitoring Console Data Quality dashboard |
| HEC | HEC token went silent · HEC requests rejected by the collector (503 left out) · HEC token configuration failed to load | HEC Token Performance |
| SC4S and Edge Processor | SC4S syslog source gone quiet · SC4S error or warning messages · Edge Processor queue filling, failing to export, or sending nothing | SC4S Syslog & Edge/Ingest Processors |
| Platform | Saturated event-processing queues (kept on request) · Skipped search percentage above 25% (kept on request) · Splunk IQ cache or setup search skipped or failed | Monitoring Console platform alerts, Splunk Cloud Health dashboard, Self-heal |

The alerts built from a dashboard run that panel's own SPL, then keep the rows the panel colors red, so the card and the dashboard agree.

- They are saved searches named **Exec Health Alert - …**, except four that keep the names they shipped with so an install that already turned one on keeps its schedule and email action: **Exec Health - Ingestion below predicted lower bound**, **Host volume 2-sigma drop**, **HEC token silence**, and **Data quality agent report** (the digest). All ship off. Self-heal does not turn any of them on, because it only touches the **Exec Health Cache - …** and **Exec Health Setup - …** searches. Enable them in **Settings > Searches, reports, and alerts**.
- Two macros apply, set in `local/macros.conf`:
  - `exec_health_default_index`: default `index=main`.
  - `exec_health_main_expected`: the data you do expect in main. The default matches nothing.
- Other thresholds reuse the dashboards' settings: `exec_health_sigma`, `exec_health_season_samples`, `exec_health_heartbeat_samples`, `exec_health_latency_sec`, `exec_health_silence_sec`, `exec_health_hec_baseline_eps`, `exec_health_hec_silence_min`, `exec_health_sc4s`, and `exec_health_edge_mstats`. The feed alerts read the `feed_catalog` you edit on Data Topology, so a catalog with nothing marked active or no `min_silence_minutes` stays quiet.
- The RED-area alert reads the status-by-area cache and ignores rows older than 60 minutes. It needs the **Exec Health Cache - Status by area** search, which ships enabled.
- For each alert, the page shows whether it is on, its last run (from the scheduler log), when it last fired (from `alert_fired` in `_audit`), and how often it fired in the last 7 days. **Check now** runs the same search live. Alerts that fired load their results automatically.
- **Ask AI: cause and fix** appears when an alert has results. It sends the alert's description and up to 25 result rows to the saved AI provider (`alert_ai`, a click-only search through `| splunkiqai`). The reply gives the likely cause, a suggested fix, how to confirm it, and a confidence. For wrong-index data, it gives the `inputs.conf` `index =` change, the HEC token's default index, or a `props.conf`/`transforms.conf` `_MetaData:Index` route. The reply is shown on the page only. It is not stored, and nothing in Splunk is changed.

### Alerts and the agent

Alerts and the Data Quality Agent answer different questions. An alert **tells you** something broke, on a schedule, whether or not anyone has the app open. The agent **helps you fix** it: it runs the checks live, adds a likely cause, a sample config, and a ticket draft, and records your decision. Both are built from the same search cores in `tools/build_dashboards.py`, so for a given check they cannot disagree.

| Check | Alert | Agent finding |
| --- | --- | --- |
| Host stopped (heartbeat gap, stopped input, down, data silent) | Host silent, down, or off its usual pattern | The four host findings |
| Host volume 2σ below its last 24 hours | Host volume far below its own last 24 hours | Host volume below learned 2-sigma bound |
| Total ingest below `predict()` | Ingestion below the predicted lower bound | Ingestion below learned predict() bound |
| Index below its usual for this hour | Index volume below its usual for this hour | Index volume below the usual level for this hour, or, while an index has fewer than `exec_health_season_samples` days of that hour, below its 7-day moving average |
| HEC token silent | HEC token went silent | HEC token silent vs learned baseline |
| SC4S errors | SC4S error or warning messages (last hour) | SC4S / syslog errors (last 15 minutes) |
| Edge Processor unhealthy | Edge Processor queue filling, failing to export, or sending nothing | Edge / Ingest Processor queue or export unhealthy |
| Instance health feature, search CPU, no live events, daily ingest below its average | None. The digest covers them | Four findings |
| Data in the wrong index, missing index, event-processing issues, HEC rejects, feeds you expect, forwarders, queues, skipped searches, this app's own searches | One alert each | None. These read log lines and the catalog, not a baseline |

How the overlap is handled:

- **One definition per check.** The Edge Processor check, for example, is one constant that both the alert and the agent finding read. The host check is the agent's own, so the alert lists the same hosts the queue does.
- **One alert per decision.** Alerts that sent you to the same place were merged. The three Edge Processor failures (export errors, queue 80% full, events in with none out) are one alert. The four ways a host can stop are one alert. Alerts that need different people stay separate, such as a feed that went quiet and a feed with the wrong sourcetype.
- **The digest repeats the rest.** **Open Data Quality Agent findings** (saved search **Exec Health - Data quality agent report**) emails every open finding. Turn on the digest for one email, or the separate alerts to route by team. Both together send the same problem twice. Each card marked **Also in the agent** names the finding it repeats.
- **The agent says which alert watches a problem.** Step 2 on the agent page names the alert for the problem you picked and links to the Alerts page.
- **No duplicate rows in the queue.** An index is judged by its same-hour level once it has enough history, and by its 7-day moving average only until then.
- **The roll-up is a summary.** The RED-area alert goes RED when any check in the area does, so it repeats the detail alerts by design. Turn it on alone for one short message.

Upgrading from 1.7.106 or earlier: **Exec Health Alert - Host quieter than its own heartbeat pattern**, **Edge Processor queue filling or failing to export**, **Edge Processor receiving events but sending none**, and **Exec Health - Host data silent with heartbeat** no longer exist. The first and last are covered by **Host silent, down, or off its usual pattern**, and the Edge pair by **Edge Processor queue filling, failing to export, or sending nothing**. If you turned any of them on in `local/savedsearches.conf`, remove that stanza and turn on the new alert.

## Splunk IQ Data Quality Agent

The agent is a **search-head loop**. It ships with **LOCAL** AI mode (no outbound LLM, no keys in the install package). You can optionally configure a provider (OpenAI, Cisco AI Defense, Azure OpenAI, Anthropic, or a custom OpenAI-compatible proxy). Each cycle:

1. **Observe** — health tiles and learned bounds: `health.log` features, live ingest, license 7-day MA, `predict()`, host 2-sigma, HEC silence, heartbeat vs data / HOST DOWN, search CPU, SC4S errors, Edge queues.
2. **Investigate** — tools: `tcpin_connections` forwarder type/connection, recent `_internal` ERROR/WARN component counts, `_introspection` CPU, Edge `mstats`.
3. **Hypothesize** — playbooks in `lookups/dq_agent_playbooks.csv` (`likely_cause`, confidence, next Splunk Web path).
4. **Propose** — suggested fix plus an `ai_brief` you can paste into Splunk AI Assistant or an approved model for a second opinion.
5. **Act** — only a human. Click **APPROVE** or **DISMISS**. That writes one record per finding to KV Store collection `dq_agent_approvals` on this search head and nothing else. Decisions survive app updates.

Every AI suggested fix is also saved to KV Store collection `dq_agent_ai_suggestions`, one record per reply, so the history survives app updates. Connection tests and failed calls are not saved. Click **LIST AI SUGGESTIONS** at the bottom of the agent page to show them all, newest first, and click it again to hide them.

A problem is marked **RECURRING** when an AI suggestion for the same issue and entity was saved at least 24 hours ago. The work queue flags it, the AI suggested fix panel shows the earlier suggestion beside the new one, and the provider is told what was suggested before and asked why it may not have held. The saved record keeps `recurring`, `first_suggested_at`, `earlier_suggestions` and `previous_suggestion`. Recurrence relies on saved suggestions, so it needs an AI provider.

A decision closes a problem for 24 hours. If the problem is still happening after that, it reopens: the queue shows it as open and RECURRING, it counts toward Queue health and the executive page's agent tile, and the provider is told about the earlier decision. A new APPROVE or DISMISS closes it for another 24 hours. Problems that have stopped firing don't reopen, and the AI suggestions list keeps showing the last recorded decision.

Selecting a row also shows a **sample config** for that kind of problem: which file, where it goes, what differs on Splunk Cloud, the sample itself, and a command and search to check the fix worked. Samples come from `lookups/dq_agent_config_samples.csv`, with one row per `fix_type`. The finding's entity is filled in, and everything in `<ANGLE_BRACKETS>` is for you to replace. The app never applies a sample, and problems with no safe config change say so instead. Packaged lookups are replaced on app upgrade, so keep your own edits to that file elsewhere.

The agent **cannot** restart forwarders, edit `inputs.conf`, rotate HEC tokens, or change indexes. UF / HEC / index repairs stay runbooks.

The page is laid out as six steps, top to bottom. To work a problem:

1. **Pick a problem.** Filter if you want (or leave `all`) and click a row in the work queue.
2. **What is wrong.** Read the severity, evidence, likely cause, suggested fix, and where to act. A note names the alert that watches the same problem, and links to the Alerts page.
3. **Suggested fix.** If an AI provider is saved, selecting a row asks it automatically and fills this step. Click the **Fix** cell in the row to ask again.
4. **Sample config and how to check the fix.** Which file to change, the sample, and a command and search to confirm. If a provider is saved, it validates them.
5. **Support ticket.** Shown only when the suggestion is to open a Splunk support ticket. **Generate** fills the template, **Copy** puts it on the clipboard. Nothing is filed.
6. **Your recorded decision.** Click **Approve** or **Dismiss** in the queue row. The decision panel fills and the row turns green. Search does not open. This app sets `outputlookup` `is_risky = false` in `default/commands.conf` so Splunk Cloud will run that write on the dashboard.

Turn on the **Open Data Quality Agent findings** digest (saved search **Exec Health - Data quality agent report**) if you want open findings emailed, and see [Alerts and the agent](#alerts-and-the-agent) before also turning on the separate alerts. Never put HEC token secrets or webhook URLs in the lookups. The AI key is entered on **AI provider setup** only.

### Optional AI provider

Use **Configure → AI provider** (or click the AI provider tile on the agent dashboard). Fill in **AI provider**, pick a **model** from the dropdown, enter the **API key**, then click **SAVE**. Search does not open. The key goes to Splunk's credential store (`storage/passwords`, app `splunk_exec_health`, realm `splunk_exec_health_ai`, name `provider_api_key`), where it is encrypted and **survives app updates**. The provider and model go to KV Store collection `dq_agent_ai_config`, which records only that a key is stored (`api_key=stored`) and its length (`key_len`). Saving then runs a **connection test** ping. Dashboards show **SET** / **MISSING**, not the key. Setup status is **READY** / **FAILED** / **LOCAL**. The connection tile is **PASS** / **TESTING** / **FAIL** / **SKIP**. Leave the key field blank on later saves to keep the stored value.

1. Pick OpenAI / Cisco AI Defense / Azure OpenAI / Anthropic / custom, pick a **model** from the dropdown, enter the key, click **SAVE**.
2. SAVE sends one short ping **directly from the search head** to the provider with `| splunkiqai` (`bin/splunkiqai.py`). Anthropic pings `https://api.anthropic.com/v1/messages` with `x-api-key` and a Claude model. No webhook, alert, or gateway is involved.
3. The connection tile is **PASS** when the provider replied, or **FAIL** with the provider's reason (for example HTTP 401 means the key was rejected). Splunk Cloud must allow outbound HTTPS to the provider host; if the reason says it cannot reach the provider, ask Splunk Support to allow it.
4. On the agent dashboard, select a finding; the ask runs automatically. The reply is stored with the request and shown under **AI suggested fix**.
5. Pick **None** and SAVE to turn the provider off. Leave the key field blank to keep a key that is already stored.

**Permissions for the key.** The REST handler `bin/healthdash.py` writes the key to `storage/passwords` as the signed-in user when SAVE is clicked, and `bin/splunkiqai.py` reads it back as the user running the search. Both need:

- the `list_storage_passwords` capability (sc_admin and admin have it; grant it to any other role that should save the key or use AI suggestions), and
- the `[passwords]` access in `metadata/default.meta`: read and write for `admin` and `sc_admin` only. Add a role there (or in `local.meta`) to let it use the stored key.

If the user lacks these, SAVE shows *The API key could not be saved to the credential store* and nothing is written. AI calls fail with *API key is not in the credential store*.

**Upgrading from 1.7.88 or earlier.** Older versions kept the key in plaintext in `dq_agent_ai_config`. That value is no longer used. Enter the key once more and click SAVE: the key moves to the credential store, and the plaintext copy in KV Store is overwritten. Until you do, the old plaintext copy stays in KV Store and AI calls fail with *API key is not in the credential store*. A SAVE with the key field blank also clears the old copy and shows the key as **MISSING**.

Until you SAVE in the UI, macros `exec_health_ai_*` remain the fallback (default `off`). HEC token secrets and webhook URLs still do not belong in this app.

How the key is kept out of searches: the key typed on the setup page goes only to the REST handler, which stores it in `storage/passwords`. No search ever carries the key, so it is not in `_audit` or the job inspector; the searches get only its length in the `tok_cfg_save` latch. `tools/validate_keys.py` fails if a catalog search uses `$tok_cfg_key$` again. `splunkiqai` reads the key from `storage/passwords` with the session key Splunk passes to the command, not from the result row. The command drops the key from its output, redacts it from error text, uses the system TLS trust store with TLS 1.2 or later, does not follow redirects, and refuses non-HTTPS, loopback, and link-local endpoints. It has no embedded keys or certificates.

## Tune thresholds

Override these macros in **Settings > Advanced search > Search macros** (or `local/macros.conf`):

| Macro | Default | Meaning |
| --- | --- | --- |
| `exec_health_idx` | `*` | Index glob for the `tstats` panels. They read index metadata, not raw events, so `*` is cheap and counts every host |
| `exec_health_sc4s_idx` | `*` | Outer bound for the SC4S error searches. They read raw events only in the index and sourcetype pairs where `tstats` found SC4S or syslog data in the same window |
| `exec_health_sigma` | `2` | Stdevs below host mean → ALERT |
| `exec_health_silence_sec` | `3600` | Seconds without data → DATA SILENT |
| `exec_health_latency_sec` | `300` | p95 index lag (seconds) before a host is DELAYED; HIGH at 3× |
| `exec_health_heartbeat_sec` | `600` | Seconds without `_internal` → missing heartbeat |
| `exec_health_drop_red_pct` | `50` | % below 7-day MA → RED |
| `exec_health_drop_yellow_pct` | `20` | % below 7-day MA → YELLOW |
| `exec_health_hec_baseline_eps` | `100` | Previous-hour events/sec before silence is RED |
| `exec_health_hec_silence_min` | `5` | Silent minutes to flag a HEC token |
| `exec_health_sc4s` | `sourcetype=sc4s* OR ...` | Syslog / SC4S filter |
| `exec_health_syslog` | `(sourcetype=sc4s* OR ...) NOT source=/*` | Syslog that arrived as syslog: the SC4S filter minus any event read from a file, which only a forwarder or local input can do. The syslog volume panels and the quiet-source alert use it |
| `exec_health_health_report` | `index=_internal source=*health.log component=PeriodicHealthReporter` | splunkd health report |
| `exec_health_hec_metrics` | `index=_introspection sourcetype=http_event_collector_metrics data.series=http_event_collector_token` | Per-token HEC metrics |
| `exec_health_hec_normalize` | `eval token='data.token_name', ...` | Maps HEC metric fields |
| `exec_health_edge_mstats` | `index=_metrics` | Edge Processor metrics |
| `exec_health_ai_mode` | `off` | `off` or `provider` |
| `exec_health_ai_provider` | `none` | `openai` / `cisco` / `azure` / `anthropic` / `custom` |
| `exec_health_ai_model` | `none` | Model id for the provider |
| `exec_health_ai_endpoint` | `none` | Provider URL; Cisco/Azure must be set |
| `exec_health_ai_inbox` | `_internal` unconfigured sourcetype | Legacy (unused; replies are stored with the request) |

## Edit the feed list and HEC token names

Both lists are KV Store lookups, so an app upgrade keeps your rows. Admins (`admin`, `sc_admin`) can change them; everyone can read them.

| Lookup | Collection | Columns |
| --- | --- | --- |
| `feed_catalog` | `exec_health_feed_catalog` | `kind` (always `index`), `index`, `expected_sourcetype`, `expected_state` (`active`, `catchall` or `disabled_expected`), `min_silence_minutes`, `notes` |
| `hec_token_map` | `exec_health_hec_token_map` | `token` (the HEC input name exactly as in `data.token_name`, never the token secret), `token_name`, `owner` |

Edit them with the Splunk App for Lookup File Editing, or with a search. Add or change a feed (using `kind:index` as the key replaces that index's row):

```
| makeresults
| eval _key="index:firewall", kind="index", index="firewall", expected_sourcetype="pan:traffic", expected_state="active", min_silence_minutes="30", notes="Perimeter firewalls"
| fields - _time
| outputlookup append=true key_field=_key feed_catalog
```

Remove a feed:

```
| inputlookup feed_catalog | where NOT (kind="index" AND index="firewall") | outputlookup feed_catalog
```

Name a HEC token:

```
| makeresults
| eval _key="my_hec_input", token="my_hec_input", token_name="Payments app", owner="payments team"
| fields - _time
| outputlookup append=true key_field=_key hec_token_map
```

**Starter rows.** After install, the scheduled search *Exec Health Setup - Add starter feed catalog rows* copies the starter rows from `lookups/feed_catalog_seed.csv` (an example feed and the catch-all indexes quarantine, lastchance and main) into the feed list once. It runs at startup and then hourly at :27; run it by hand to fill the list right away. It also writes a row with `kind="marker"` that no panel shows. While that row exists, the search writes nothing, so it never touches your edits. Delete the marker only if you want the starter rows back.

**Upgrading from 1.7.100 or earlier.** These lists used to be `lookups/feed_catalog.csv` and `lookups/hec_token_map.csv`, which every upgrade replaced. Add your feeds and token names again with the searches above; after that, upgrades keep them.

## Heartbeat vs data

| State | Meaning |
| --- | --- |
| OK | Recent indexed data |
| DELAYED | Data older than 15 minutes |
| DATA SILENT | `_internal` heartbeat is fresh, indexed data is not |
| HEARTBEAT ONLY | Heartbeat exists, no indexed data in range |
| HOST DOWN | Neither heartbeat nor data |

DATA SILENT is the failure mode this app is built to catch: the UF/HF is up, the pipeline is not.

## Edge Processor empty panels

Edge tiles use `mstats rate_sum` against the Edge Processor counters in `_metrics`. If those panels are empty, Edge Processor is not emitting metrics to this search head; `_internal` edge / Ingest Actions logs still populate the lower tables.

**Filter efficiency** is `(events_in - events_out) / events_in`. Treat a high percentage as “pipelines are dropping or routing away from indexers,” not as a hardware fault by itself.

## Search load

- Prefer `tstats` / `mstats` over raw event scans. Ingestion latency on Host Heartbeat now reads `tstats` per host per minute (`min`/`max` of `_indextime`) instead of every raw event in the last 15 minutes, so each figure is within about 30 seconds of the per-event value.
- License GB/day reads `license_usage.log`, which is already summarized.
- Pages do not auto-refresh. Each search runs once per page load, and sections that need the same search share one request.
- Narrow `exec_health_idx` only to exclude indexes from every panel; `tstats` over `*` reads metadata, not raw events.

### Result caches (large estates)

The heaviest panels are answered from KV Store instead of rerunning their search on every page load. Each one has a scheduled **Exec Health Cache - …** search that runs the same SPL as the live panel, writes the rows to its own `exec_health_cache_*` collection, and records when it ran in `exec_health_cache_meta`. When a page asks for that panel, the REST handler reads the record (one KV Store REST call, no search) and, if the cache is fresh, runs a short `inputlookup` instead.

Each cache record carries the app version that wrote it. After an upgrade, panels ignore caches from the older version and run live until the next scheduled run refills them, so a change in classification logic never shows old rows.

| Cache search | Panels | Runs | Used while younger than |
| --- | --- | --- | --- |
| License usage by day | Executive daily ingestion chart and top indexes; also read by the status-by-area and agent caches | hourly at :08 | 65 min |
| Executive status by area | Executive status by area, overall health | every 5 min | 15 min |
| Data quality agent findings | Agent work queue, executive agent tile | every 15 min | 30 min |
| Host 24-hour volume baseline | Host Heartbeat 2-sigma table | every 15 min | 20 min |
| Host heartbeat pattern | Host Heartbeat usual-gap table | hourly | 2 h 10 min |
| Host / Index same-hour volume | Host Heartbeat and executive same-hour tables | hourly | 65 min |
| Feed catalog empty hours | Executive empty-hours table | hourly | 65 min |
| Data topology map | Data Topology full map | every 30 min | 60 min |
| Knowledge object usage | Knowledge objects last-used / views | hourly | 2 h 10 min |

- **License usage is read once an hour.** The license cache keeps one row per complete day and index for 15 days. Before, the status-by-area cache rescanned 15 days of `license_usage.log` every 5 minutes, and the Executive page scanned it twice on each load. The status-by-area and agent caches have no live fallback for this one check: until the license cache first runs after install, they skip the daily-ingestion row and finding.
- **Decisions stay live.** The findings cache holds only the raw issues. APPROVE / DISMISS status, playbooks, and the AI brief are applied when the page reads it, so a decision shows at once.
- **Heartbeat stays current.** The heartbeat cache holds the 7-day gap statistics; every read adds a 2-hour `tstats` for the newest heartbeat, so a host that went quiet after the cache ran is still flagged.
- **Knowledge-object usage is incremental.** Each hourly run rescans only yesterday and today of `_internal` web access and scheduler logs and keeps one row per object per day for 92 days. The page uses the cache only once it covers the 7/30/90-day window you picked; until then it runs the live search. Run **Exec Health Cache - Knowledge object usage backfill (90 days)** once by hand after install to load the history right away.
- **Always a fallback.** A missing, stale, or failed cache runs the live search exactly as before. Every page shows a note at the very top, above the title, with the time of the oldest cache it used and a **Run live** link (adds `?live=1`, which skips every cache for that page).
- The cache searches ship **scheduled** (`enableSched = 1`) because they only write this app's own collections; they have no alert or email action. Disable any of them in **Settings > Searches, reports, and alerts** and its panel goes back to running live. The collections are not replicated to indexers and are safe to empty.
- Scheduled searches owned by `nobody` run as Splunk's system user; if your stack restricts that user, set the owner of the cache searches to an admin.

This app is an executive overlay. It does not replace the Cloud Monitoring Console.

## Rebuild dashboards / package

The view XML, `default/savedsearches.conf` and `default/health_queries.json` are generated from `tools/build_dashboards.py`. The pages themselves are HTML in `appserver/static`. `tools/validate_keys.py` checks every conf key, macro, lookup, the query catalog and the REST handler; `package.sh` runs it and refuses to package on errors.

```bash
python3 tools/build_dashboards.py   # or, when only searches changed:
python3 -c "import sys; sys.path.insert(0,'tools'); import build_dashboards as b; b.emit_searches()"
python3 tools/validate_keys.py
bash tools/package.sh
```

`tools/package.sh` writes `dist/splunk_exec_health-<version>.spl` with 644 file modes, `bin/splunkiqai.py` and `bin/healthdash.py` as the only Python, and no `local/` or `tools/`. AppInspect 4.x under Python 3.10 should report 0 failures under both the `cloud` and `private_app` tags. The warnings it still shows are expected: `collections.conf` is present (informational), the two Python files are Python 3 only, the `[outputlookup]` stanza in `commands.conf` overrides a built-in that has no script of its own, and two checks (binary compatibility and symlinks) only run on Linux or through the AppInspect API. Validate Cloud self-service install with AppInspect 4.x:

```bash
splunk-appinspect inspect dist/splunk_exec_health-1.7.114.spl --mode precert --included-tags cloud --included-tags private_app
```
