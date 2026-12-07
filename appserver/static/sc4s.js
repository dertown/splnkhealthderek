/* SC4S Syslog & Edge/Ingest Processors. Each panel loads on its own.
   The path check compares each syslog data source (sourcetype and source) with the ingestion path
   Data Topology gives it. Reads named searches only; nothing here changes Splunk. */
(function () {
  var esc = Health.esc;
  var $ = function (id) { return document.getElementById(id); };
  Health.link('home', 'executive_overview');

  function series(rows) {
    return Object.keys(rows[0] || {}).filter(function (key) { return key !== '_time' && key !== '_span' && key.charAt(0) !== '_'; }).slice(0, 6);
  }

  // ---- Syslog path check ----------------------------------------------------------------------
  var PATHS = {
    'NOT SYSLOG': { kind: 'down', label: 'Not syslog', bar: 'Not syslog: read by a forwarder or from a file', rank: 1 },
    'UNCLEAR': { kind: 'late', label: 'Unclear', bar: 'Unclear', rank: 2 },
    'HEC OR EDGE': { kind: 'req', label: 'Via HEC or Edge', bar: 'Via HEC or Edge Processor', rank: 3 },
    'SYSLOG': { kind: 'use', label: 'From syslog', bar: 'From syslog or SC4S', rank: 4 },
    'IGNORED': { kind: 'off', label: 'Ignored', bar: 'Ignored by you', rank: 5 }
  };
  var ORDER = ['NOT SYSLOG', 'UNCLEAR', 'HEC OR EDGE', 'SYSLOG', 'IGNORED'];
  var checkRows = [];
  var view = 'check';

  // Ignored sources are remembered in this browser only. Nothing is written to Splunk.
  var IGNORE_KEY = 'exec_health_sc4s_ignored';
  var ignored = {};
  try { ignored = JSON.parse(window.localStorage.getItem(IGNORE_KEY) || '{}') || {}; } catch (err) { ignored = {}; }
  function saveIgnored() { try { window.localStorage.setItem(IGNORE_KEY, JSON.stringify(ignored)); } catch (err) {} }
  function rowKey(row) { return [row.host, row.sourcetype, row.source].join('|'); }
  function needsLook(row) { return row.syslog_path === 'NOT SYSLOG' || row.syslog_path === 'UNCLEAR'; }
  // The result a row is shown with: a problem row the user has ignored becomes IGNORED.
  function statusOf(row) {
    if (needsLook(row) && ignored[rowKey(row)]) return 'IGNORED';
    return PATHS[row.syslog_path] ? row.syslog_path : 'UNCLEAR';
  }

  function pathOf(row) { return PATHS[statusOf(row)]; }

  function isFile(source) { return /^(\/|[A-Za-z]:\\)/.test(String(source || '')); }

  function why(row) {
    var path = row.ingest_method || 'unknown';
    if (row.syslog_path === 'NOT SYSLOG') {
      return isFile(row.source)
        ? 'The source is a file (' + row.source + '). Only a forwarder or a local input reads files, so this is not a syslog message even though the sourcetype says syslog. Point the senders at SC4S or a syslog port, or rename the sourcetype.'
        : 'It arrived through a forwarder (' + path + '), not a syslog port or SC4S. Check how the sender is configured.';
    }
    if (row.syslog_path === 'UNCLEAR') return 'Ingestion path is ' + path + '. There is not enough evidence to say whether this arrived as syslog. Check the input on the receiving host.';
    if (row.syslog_path === 'HEC OR EDGE') return 'Arrived by ' + path + '. SC4S and the Edge Processor deliver this way, so this is expected for syslog.';
    return 'Arrived as syslog (' + path + ').';
  }

  function paintCheck() {
    var counts = { 'NOT SYSLOG': 0, 'UNCLEAR': 0, 'HEC OR EDGE': 0, 'SYSLOG': 0, 'IGNORED': 0 };
    var events = { 'NOT SYSLOG': 0, 'UNCLEAR': 0, 'HEC OR EDGE': 0, 'SYSLOG': 0, 'IGNORED': 0 };
    checkRows.forEach(function (row) {
      var key = statusOf(row);
      counts[key] += 1;
      events[key] += Health.num(row.events);
    });
    // Ignored sources are set aside: they no longer count towards the verdict.
    var total = checkRows.length - counts.IGNORED;
    var all = ORDER.reduce(function (sum, k) { return k === 'IGNORED' ? sum : sum + events[k]; }, 0);
    var setAside = counts.IGNORED ? ' ' + counts.IGNORED + ' ignored by you ' + (counts.IGNORED === 1 ? 'is' : 'are') + ' not counted.' : '';
    var tone, head, sub;
    if (!checkRows.length) {
      tone = '';
      head = 'No syslog or SC4S data found in the last 24 hours.';
      sub = 'If you expect syslog here, check the exec_health_sc4s macro matches your sourcetypes.';
    } else if (!total) {
      tone = 'ok';
      head = 'Nothing left to review. Every source that did not arrive as syslog has been ignored.';
      sub = setAside.trim() + ' Choose Ignored to review or restore them.';
    } else if (counts['NOT SYSLOG']) {
      tone = 'bad';
      var share = all ? Math.round(events['NOT SYSLOG'] / all * 100) : 0;
      head = counts['NOT SYSLOG'] + ' of ' + total + ' syslog data sources did not arrive as syslog (' + share + '% of the events).';
      sub = 'They are labelled syslog but were read from a file or sent by a forwarder. Sources read from a file are left out of the syslog volume panels below.' + setAside;
    } else if (counts.UNCLEAR) {
      tone = 'warn';
      head = 'No syslog source was read by a forwarder, but ' + counts.UNCLEAR + ' of ' + total + ' could not be confirmed.';
      sub = 'Open the unclear rows to see the ingestion path that was inferred.' + setAside;
    } else {
      tone = 'ok';
      head = 'All ' + total + ' syslog data sources arrived as syslog, SC4S, HEC, or Edge Processor.';
      sub = 'None was read by a forwarder or from a file.' + setAside;
    }
    $('pathVerdict').innerHTML = '<div class="verdict ' + tone + '" role="status"><p><b>' + esc(head) + '</b></p>' + (sub ? '<p>' + esc(sub) + '</p>' : '') + '</div>';
    Health.stack($('pathBar'), ORDER.map(function (k) { return { kind: PATHS[k].kind, n: counts[k], label: PATHS[k].bar }; }),
      function (kind) {
        var key = ORDER.filter(function (k) { return PATHS[k].kind === kind; })[0];
        view = key; paintTable();
      }, 'Syslog data sources by ingestion path');
    paintTable();
  }

  function action(row) {
    var key = esc(rowKey(row));
    if (statusOf(row) === 'IGNORED') {
      return '<button type="button" class="btn secondary" data-restore="' + key + '" title="Show this source under Needs a look again">Restore</button>';
    }
    if (needsLook(row)) {
      return '<button type="button" class="btn secondary" data-ignore="' + key + '" title="Remove this source from Needs a look. Saved in this browser only.">Ignore</button>';
    }
    return '';
  }

  function paintTable() {
    $('showCheck').className = 'btn secondary' + (view === 'check' ? ' on' : '');
    $('showAllPaths').className = 'btn secondary' + (view === 'all' ? ' on' : '');
    $('showIgnored').className = 'btn secondary' + (view === 'IGNORED' ? ' on' : '');
    var rows = view === 'all' ? checkRows
      : view === 'check' ? checkRows.filter(function (r) { var k = statusOf(r); return k === 'NOT SYSLOG' || k === 'UNCLEAR'; })
      : checkRows.filter(function (r) { return statusOf(r) === view; });
    $('pathNote').textContent = view === 'all' || view === 'check' ? '' : 'Showing only: ' + PATHS[view].bar + '. Choose Needs a look or All sources to change.';
    var el = $('pathTable');
    if (!checkRows.length) { el.innerHTML = '<p class="note">Nothing to compare.</p>'; return; }
    if (!rows.length) { el.innerHTML = '<p class="note">' + (view === 'check' ? 'Nothing needs a look. Choose All sources to list them' + (Object.keys(ignored).length ? ', or the Ignored bar segment to restore ignored ones.' : '.') : 'No source is in this state.') + '</p>'; return; }
    var shown = rows.slice(0, 100);
    var html = '<div class="table-wrap"><table class="hostboard"><thead><tr><th>Result</th><th>Host</th><th>Data source (sourcetype)</th><th>Source</th><th>Ingestion path</th><th>Events (24h)</th><th>What it means</th><th>Action</th></tr></thead><tbody>';
    shown.forEach(function (row) {
      var p = pathOf(row);
      html += '<tr class="lv-' + (p.kind === 'down' ? 'down' : p.kind === 'late' ? 'late' : 'ok') + '"><td>' + Health.chip(p.kind, p.label) + '</td>'
        + '<td>' + esc(row.host) + '</td><td>' + esc(row.sourcetype) + '</td><td class="means">' + esc(row.source) + '</td>'
        + '<td>' + esc(row.ingest_method) + '</td><td>' + esc(Health.num(row.events).toLocaleString()) + '</td>'
        + '<td class="means">' + esc(why(row)) + '</td>'
        + '<td>' + action(row) + '</td></tr>';
    });
    html += '</tbody></table></div>';
    if (rows.length > shown.length) html += '<p class="note">Showing the first ' + shown.length + ' of ' + rows.length + '.</p>';
    el.innerHTML = html;
  }

  // One listener for the Ignore and Restore buttons, which are redrawn with the table.
  $('pathTable').addEventListener('click', function (event) {
    var button = event.target && event.target.closest ? event.target.closest('button[data-ignore], button[data-restore]') : null;
    if (!button) return;
    var ignore = button.getAttribute('data-ignore');
    var restore = button.getAttribute('data-restore');
    if (ignore) ignored[ignore] = Date.now();
    if (restore) delete ignored[restore];
    saveIgnored();
    if (view === 'IGNORED' && !checkRows.some(function (r) { return statusOf(r) === 'IGNORED'; })) view = 'check';
    paintCheck();
  });

  $('showCheck').addEventListener('click', function () { view = 'check'; paintTable(); });
  $('showAllPaths').addEventListener('click', function () { view = 'all'; paintTable(); });
  $('showIgnored').addEventListener('click', function () { view = 'IGNORED'; paintTable(); });

  Health.query('sc4s_paths').then(function (rows) {
    checkRows = rows || [];
    paintCheck();
  }, function (error) {
    Health.fail($('pathVerdict'), error);
    Health.fail($('pathTable'), error);
  });

  // ---- Volume ---------------------------------------------------------------------------------
  Health.query('sc4s_time').then(function (rows) { Charts.line($('sc4s'), rows, '_time', series(rows)); }, function (e) { Health.fail($('sc4s'), e); });
  Health.query('indexed').then(function (rows) { Charts.line($('indexed'), rows, '_time', series(rows)); }, function (e) { Health.fail($('indexed'), e); });
  Health.query('sc4s_hosts').then(function (rows) { Health.table($('hosts'), rows); }, function (e) { Health.fail($('hosts'), e); });
  Health.query('sc4s_errors').then(function (rows) { Health.table($('errors'), rows); }, function (e) { Health.fail($('errors'), e); });

  // ---- Edge Processor -------------------------------------------------------------------------
  var edge = null, queue = null;
  function paintEdgeVerdict() {
    if (edge === null || queue === null) return;
    var inEps = Health.num(edge.events_in_eps), outEps = Health.num(edge.events_out_eps);
    var worst = queue.reduce(function (acc, r) { return Math.max(acc, Health.num(r.queue_fill_pct)); }, 0);
    var errs = queue.reduce(function (acc, r) { return acc + Health.num(r.export_errors_per_sec); }, 0);
    var tone, head, sub = '';
    if (!queue.length && !inEps && !outEps) {
      tone = '';
      head = 'No Edge Processor metrics found.';
      sub = 'If you use an Edge Processor, check that exec_health_edge_mstats points at the index holding its metrics.';
    } else if ((inEps > 0 && outEps === 0) || errs > 0 || worst >= 80) {
      tone = 'bad';
      head = inEps > 0 && outEps === 0 ? 'The Edge Processor is receiving events and sending none out.'
        : errs > 0 ? 'The Edge Processor is failing to export data.' : 'An Edge Processor queue is nearly full (' + worst + '%).';
      sub = 'Check the destination, credentials, and network from the processor. A full queue backs data up.';
    } else if (worst >= 50) {
      tone = 'warn';
      head = 'An Edge Processor queue is over half full (' + worst + '%).';
      sub = 'It is still passing data. Watch whether it keeps filling.';
    } else {
      tone = 'ok';
      head = 'The Edge Processor is passing data on.';
      sub = inEps ? inEps + ' events a second in, ' + outEps + ' out. The rest was filtered.' : '';
    }
    $('edgeVerdict').innerHTML = '<div class="verdict ' + tone + '" role="status"><p><b>' + esc(head) + '</b></p>' + (sub ? '<p>' + esc(sub) + '</p>' : '') + '</div>';
  }

  Health.query('edge_summary').then(function (rows) {
    edge = rows[0] || {};
    Health.stats($('stats'), [
      { val: edge.events_in_eps || '0', lbl: 'Edge events in / sec' },
      { val: edge.events_out_eps || '0', lbl: 'Edge events out / sec' },
      { val: (edge.filter_efficiency_pct || '0') + '%', lbl: 'Filtered out (efficiency)' },
      { val: edge.bytes_in_mbps || '0', lbl: 'Edge MB/s in' }
    ]);
    paintEdgeVerdict();
  }, function (e) { Health.fail($('stats'), e); Health.fail($('edgeVerdict'), e); });
  Health.query('edge_tp').then(function (rows) { Health.table($('edge'), rows); }, function (e) { Health.fail($('edge'), e); });
  Health.query('edge_queue').then(function (rows) { queue = rows; Health.table($('queue'), rows); paintEdgeVerdict(); }, function (e) { Health.fail($('queue'), e); queue = []; paintEdgeVerdict(); });
  Health.query('edge_logs').then(function (rows) { Health.table($('logs'), rows); }, function (e) { Health.fail($('logs'), e); });
  Health.query('ingest_actions').then(function (rows) { Charts.line($('blocked'), rows, '_time', series(rows)); }, function (e) { Health.fail($('blocked'), e); });
})();
