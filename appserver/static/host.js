/* Host Heartbeat & Instance Health.
   Reads named searches only. The summary, the fleet bar, the heartbeat strips and the host list
   all use one classification, so they cannot disagree:
     down    no heartbeat and no data
     silent  still has a heartbeat but no data (or never sent data)
     low     heartbeat gap is longer than this host's own usual pattern
     late    data is arriving but its newest event is over 15 minutes old
     ok      phoning home and sending data
   Nothing here changes Splunk except Self-heal, which asks first. */
(function () {
  var esc = Health.esc;
  var $ = function (id) { return document.getElementById(id); };
  Health.link('home', 'executive_overview');

  var BUCKET = 900;            // 15 minutes, the strip cell width in seconds
  var CELLS = 96;              // 24 hours of 15-minute cells
  var LEVELS = {
    down:   { label: 'Down',          rank: 0, bar: 'Down' },
    silent: { label: 'No data',       rank: 1, bar: 'Heartbeat but no data' },
    low:    { label: 'Heartbeat low', rank: 2, bar: 'Heartbeat low' },
    late:   { label: 'Delayed',       rank: 3, bar: 'Delayed' },
    ok:     { label: 'Healthy',       rank: 4, bar: 'Healthy' }
  };
  var ORDER = ['down', 'silent', 'low', 'late', 'ok'];

  var model = { hosts: {}, list: [], counts: {}, view: 'problems', level: '' };

  // ---- small helpers ------------------------------------------------------------------
  function ago(sec) {
    if (sec === null || sec === undefined || sec === '' || isNaN(Number(sec))) return 'never';
    var s = Math.max(0, Math.round(Number(sec)));
    if (s < 60) return s < 10 ? 'just now' : s + ' s ago';
    var m = Math.round(s / 60);
    if (m < 60) return m + ' min ago';
    var h = Math.floor(m / 60);
    if (h < 48) return h + ' h' + (m % 60 ? ' ' + (m % 60) + ' min' : '') + ' ago';
    return Math.floor(h / 24) + ' d ago';
  }

  function span(sec) {
    var s = Math.round(Number(sec));
    if (isNaN(s) || s <= 0) return '';
    if (s < 90) return s + ' s';
    if (s < 5400) return Math.round(s / 60) + ' min';
    return (s / 3600).toFixed(1).replace(/\.0$/, '') + ' h';
  }

  function dot(level) { return '<i class="dot ' + level + '" aria-hidden="true"></i>'; }
  function chip(level) { return '<span class="hb ' + level + '">' + dot(level) + esc(LEVELS[level].label) + '</span>'; }

  function levelOf(rec) {
    if (rec.state === 'HOST DOWN') return 'down';
    if (rec.state === 'DATA SILENT' || rec.state === 'HEARTBEAT ONLY') return 'silent';
    if (rec.band === 'QUIET') return 'low';
    if (rec.state === 'DELAYED') return 'late';
    return 'ok';
  }

  function meaning(rec, level) {
    var usual = span(rec.usualSec), now = ago(rec.hbSec);
    if (level === 'down') return 'No heartbeat and no data. Check power, network, and splunkd on the host.';
    if (level === 'silent') {
      return rec.state === 'HEARTBEAT ONLY'
        ? 'Phoning home, but it has sent no data to the indexes this app watches. Check its inputs and outputs.'
        : 'Still phoning home, so the host is up, but no data for longer than the silence limit. An input or its output has stopped. Check inputs.conf, outputs.conf, and blocked queues.';
    }
    if (level === 'low') {
      return 'Heartbeat is slower than this host\'s own usual pattern' + (usual ? ' (usually every ' + usual + ', last heard ' + now + ')' : '')
        + '. It may be about to go down. Check the network and splunkd.';
    }
    if (level === 'late') return 'Data is arriving, but the newest event is over 15 minutes old. Check the network path and indexer load.';
    return 'Phoning home and sending data.';
  }

  function list(value) { return value === undefined || value === null ? [] : [].concat(value); }

  // ---- the shared host records ----------------------------------------------------------
  function buildHosts(phone, learned) {
    model.hosts = {};
    phone.forEach(function (row) {
      model.hosts[row.host] = {
        host: row.host, state: row.state,
        hbSec: row._heartbeat_sec === undefined || row._heartbeat_sec === '' ? null : Number(row._heartbeat_sec),
        dataSec: row._data_sec === undefined || row._data_sec === '' ? null : Number(row._data_sec),
        band: '', usualSec: null
      };
    });
    learned.forEach(function (row) {
      var rec = model.hosts[row.host];
      if (!rec) return; // a host with no row in the list is outside the 24-hour window
      rec.band = row.heartbeat_band;
      rec.usualSec = row._usual_sec === undefined || row._usual_sec === '' ? null : Number(row._usual_sec);
      if (rec.hbSec === null && row._current_sec !== undefined && row._current_sec !== '') rec.hbSec = Number(row._current_sec);
    });
    model.list = Object.keys(model.hosts).map(function (name) {
      var rec = model.hosts[name];
      rec.level = levelOf(rec);
      return rec;
    }).sort(function (a, b) {
      return LEVELS[a.level].rank - LEVELS[b.level].rank || (b.hbSec || 0) - (a.hbSec || 0) || (a.host < b.host ? -1 : 1);
    });
  }

  // Totals come from the state-count search, which is exact for any fleet size. The host
  // list is used only to move low-heartbeat hosts out of Healthy or Delayed.
  function fleetCounts(counts) {
    var seg = { down: counts['HOST DOWN'] || 0, silent: (counts['DATA SILENT'] || 0) + (counts['HEARTBEAT ONLY'] || 0),
      low: 0, late: counts.DELAYED || 0, ok: counts.OK || 0 };
    model.list.forEach(function (rec) {
      if (rec.level !== 'low') return;
      seg.low++;
      if (rec.state === 'DELAYED') seg.late = Math.max(0, seg.late - 1);
      else seg.ok = Math.max(0, seg.ok - 1);
    });
    seg.total = seg.down + seg.silent + seg.low + seg.late + seg.ok;
    return seg;
  }

  // ---- summary ----------------------------------------------------------------------------
  function paintVerdict(seg) {
    var el = $('verdict');
    if (!seg.total) {
      el.innerHTML = '<div class="verdict"><p>No hosts matched this filter in the last 24 hours.</p><p>Clear the host filter, or widen it with *.</p></div>';
      $('fleet').innerHTML = '';
      return;
    }
    var bad = seg.down + seg.silent, warn = seg.low + seg.late, problems = bad + warn;
    var kind = bad ? 'bad' : (warn ? 'warn' : 'ok');
    var parts = [];
    if (seg.down) parts.push(seg.down + ' down');
    if (seg.silent) parts.push(seg.silent + ' with a heartbeat but no data');
    if (seg.low) parts.push(seg.low + ' with a low heartbeat');
    if (seg.late) parts.push(seg.late + ' delayed');
    var head = problems
      ? problems + ' of ' + seg.total + ' hosts need a look: ' + parts.join(', ') + '.'
      : 'All ' + seg.total + ' hosts are phoning home and sending data on their usual pattern.';
    var hint = problems
      ? 'Start with the red rows in the host list, then the strips below. Click any host to look at it alone.'
      : 'Nothing to do here. The strips and tables below show the detail.';
    el.innerHTML = '<div class="verdict ' + kind + '" role="status"><p><b>' + esc(head) + '</b></p><p>' + esc(hint) + '</p></div>';
  }

  function paintFleet(seg) {
    var el = $('fleet');
    if (!seg.total) return;
    var bar = '<div class="fleetbar" role="img" aria-label="Hosts by state">';
    var key = '<div class="fleetkey">';
    ORDER.forEach(function (level) {
      var n = seg[level];
      if (n) bar += '<button type="button" class="seg ' + level + '" style="flex-grow:' + n + '" data-level="' + level + '" title="' + esc(LEVELS[level].bar + ': ' + n + '. Click to list them.') + '"></button>';
      key += '<button type="button" class="fk' + (n ? '' : ' none') + '" data-level="' + level + '"' + (n ? '' : ' disabled') + '>' + dot(level)
        + '<b>' + n + '</b> ' + esc(LEVELS[level].bar) + '</button>';
    });
    el.innerHTML = bar + '</div>' + key + '</div>';
    Array.prototype.forEach.call(el.querySelectorAll('[data-level]'), function (btn) {
      btn.addEventListener('click', function () {
        model.view = 'level';
        model.level = btn.getAttribute('data-level');
        paintList();
        $('hostlist').scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });
  }

  // ---- host list --------------------------------------------------------------------------
  function paintList() {
    var el = $('phone');
    var problems = model.list.filter(function (r) { return r.level !== 'ok'; });
    var rows = model.view === 'all' ? model.list
      : model.view === 'level' ? model.list.filter(function (r) { return r.level === model.level; })
      : problems;
    $('showProblems').className = 'btn secondary' + (model.view === 'problems' ? ' on' : '');
    $('showAll').className = 'btn secondary' + (model.view === 'all' ? ' on' : '');
    $('showProblems').textContent = 'Needs attention (' + problems.length + ')';
    $('showAll').textContent = 'All hosts (' + model.list.length + ')';
    var note = $('listNote');
    note.textContent = model.view === 'level'
      ? 'Showing hosts that are: ' + LEVELS[model.level].bar + '. Choose Needs attention or All hosts to change.'
      : (model.list.length >= 300 ? 'The list holds the 300 worst hosts. Use the host filter to narrow it.' : '');
    if (!model.list.length) { el.innerHTML = '<p class="note">No hosts to list.</p>'; return; }
    if (!rows.length) {
      el.innerHTML = '<p class="note">' + (model.view === 'problems' ? 'No host needs attention. Choose All hosts to list them.' : 'No host is in this state.') + '</p>';
      return;
    }
    var shown = rows.slice(0, 50);
    var html = '<div class="table-wrap"><table class="hostboard"><thead><tr><th>Status</th><th>Host</th><th>Last heartbeat</th><th>Last data</th><th>What it means</th></tr></thead><tbody>';
    shown.forEach(function (rec) {
      var usual = span(rec.usualSec);
      html += '<tr class="lv-' + rec.level + '"><td>' + chip(rec.level) + '</td>'
        + '<td><button type="button" class="host-link" data-host="' + esc(rec.host) + '" title="Show only this host">' + esc(rec.host) + '</button></td>'
        + '<td>' + esc(ago(rec.hbSec)) + (usual ? '<div class="note">usually every ' + esc(usual) + '</div>' : '') + '</td>'
        + '<td>' + esc(ago(rec.dataSec)) + '</td>'
        + '<td class="means">' + esc(meaning(rec, rec.level)) + '</td></tr>';
    });
    html += '</tbody></table></div>';
    if (rows.length > shown.length) html += '<p class="note">Showing the worst ' + shown.length + ' of ' + rows.length + '. Use the host filter to narrow the list.</p>';
    el.innerHTML = html;
    Array.prototype.forEach.call(el.querySelectorAll('.host-link'), function (btn) {
      btn.addEventListener('click', function () { focusHost(btn.getAttribute('data-host')); });
    });
  }

  function focusHost(name) {
    if (!/^[\w.:*\-]{1,128}$/.test(name)) return;
    $('host').value = name;
    load();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  // ---- heartbeat strips -------------------------------------------------------------------
  function legendHtml() {
    return '<span><i class="cell ok"></i>Normal heartbeat</span><span><i class="cell low"></i>Low: far fewer events than this host usually sends</span>'
      + '<span><i class="cell none"></i>None: silence</span><span><i class="cell pre"></i>Before the first heartbeat in this window</span>'
      + '<span><i class="cell now"></i>Still in progress</span>';
  }

  function stampOf(bucket) {
    return new Date(bucket * BUCKET * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function strip(row) {
    var times = list(row.beat_times), counts = list(row.beat_counts);
    var seen = {};
    times.forEach(function (t, i) { seen[Math.floor(Number(t) / BUCKET)] = Number(counts[i]); });
    var typical = Number(row.typical_count) || 0;
    var first = Math.floor(Number(row.first_beat) / BUCKET);
    var nowBucket = Math.floor(Date.now() / 1000 / BUCKET);
    var cells = '', gaps = 0, lows = 0;
    for (var i = CELLS - 1; i >= 0; i--) {
      var b = nowBucket - i, n = seen[b];
      var cls, tip;
      if (i === 0) { cls = n ? 'ok' : 'now'; tip = n ? n + ' events so far' : 'in progress'; }
      else if (!n) { cls = b < first ? 'pre' : 'none'; tip = b < first ? 'before the first heartbeat in this window' : 'no heartbeat'; if (cls === 'none') gaps++; }
      else if (typical && n < typical * 0.5) { cls = 'low'; tip = n + ' events, usually about ' + Math.round(typical); lows++; }
      else { cls = 'ok'; tip = n + ' events'; }
      cells += '<i class="cell ' + cls + '" title="' + esc(stampOf(b) + ' · ' + tip) + '"></i>';
    }
    return { html: cells, gaps: gaps, lows: lows };
  }

  function paintStrips(rows) {
    var el = $('stripOut');
    if (!rows.length) { el.innerHTML = '<p class="note">No heartbeat events were found for this filter in the last 24 hours.</p>'; return; }
    var html = '<div class="strip-axis"><span>24 hours ago</span><span>12 hours ago</span><span>now</span></div>';
    var quiet = 0;
    rows.forEach(function (row) {
      var rec = model.hosts[row.host];
      var level = rec ? rec.level : (Number(row.age_sec) > 1800 ? 'low' : 'ok');
      if (level !== 'ok') quiet++;
      var s = strip(row);
      var summary = LEVELS[level].label + '. Last heartbeat ' + ago(row.age_sec) + '. ' + s.gaps + ' silent and ' + s.lows + ' low periods in the last 24 hours.';
      html += '<div class="strip-row"><div class="strip-host">' + chip(level) + ' <button type="button" class="host-link" data-host="' + esc(row.host) + '" title="Show only this host">' + esc(row.host) + '</button></div>'
        + '<div class="strip" role="img" aria-label="' + esc(row.host + '. ' + summary) + '">' + s.html + '</div>'
        + '<div class="strip-meta">Last heartbeat ' + esc(ago(row.age_sec)) + '<div class="note">' + (s.gaps || s.lows ? esc(s.gaps + ' silent, ' + s.lows + ' low') : 'no gaps in 24 h') + '</div></div></div>';
    });
    if (!quiet) html += '<p class="note">Every one of these hosts is beating normally. They are simply the 12 that have been quiet the longest.</p>';
    el.innerHTML = html;
    Array.prototype.forEach.call(el.querySelectorAll('.host-link'), function (btn) {
      btn.addEventListener('click', function () { focusHost(btn.getAttribute('data-host')); });
    });
  }

  // ---- loading ----------------------------------------------------------------------------
  function load() {
    var params = { host_filter: $('host').value || '*' };
    $('allHosts').hidden = params.host_filter === '*';
    model.view = 'problems';
    model.level = '';

    Promise.all([
      Health.query('state_counts', params),
      Health.query('phone_home', params),
      Health.query('heartbeat_learned', params).catch(function () { return []; })
    ]).then(function (res) {
      var counts = {};
      res[0].forEach(function (row) { counts[row.state] = Health.num(row.hosts); });
      model.counts = counts;
      buildHosts(res[1], res[2]);
      var seg = fleetCounts(counts);
      paintVerdict(seg);
      paintFleet(seg);
      paintList();
      Health.table($('phoneRaw'), res[1]);
      Health.table($('heartbeatBand'), res[2], [
        { key: 'host', label: 'Host' }, { key: 'usual_gap', label: 'Usual gap' },
        { key: 'current', label: 'Current gap' }, { key: 'bound', label: 'Flag after' },
        { key: 'samples', label: 'Gaps seen' }, { key: 'heartbeat_band', label: 'Pattern' }
      ]);
      return Health.query('heartbeat_strips', params).then(paintStrips, function (error) { Health.fail($('stripOut'), error); });
    }).catch(function (error) {
      Health.fail($('verdict'), error);
      $('fleet').innerHTML = '';
    });

    Health.query('latency', params).then(function (rows) { Health.table($('latency'), rows); }, function (error) { Health.fail($('latency'), error); });
    Health.query('baseline', params).then(function (rows) { Health.table($('baseline'), rows); }, function (error) { Health.fail($('baseline'), error); });
    Health.query('host_season', params).then(function (rows) {
      Health.table($('hostSeason'), rows, [
        { key: 'host', label: 'Host' }, { key: 'hour', label: 'Hour' },
        { key: 'events', label: 'Events' }, { key: 'typical', label: 'Usual for this hour' },
        { key: 'lower', label: 'Low line' }, { key: 'samples', label: 'Days' },
        { key: 'season_state', label: 'This hour' }
      ]);
    }, function (error) { Health.fail($('hostSeason'), error); });
    Health.query('features').then(function (rows) { Health.table($('features'), rows); }, function (error) { Health.fail($('features'), error); });
    Health.query('introspection').then(function (rows) { Health.table($('intro'), rows); }, function (error) { Health.fail($('intro'), error); });
    Health.query('ingest_actions').then(function (rows) {
      Charts.line($('queues'), rows, '_time', Object.keys(rows[0] || {}).filter(function (key) {
        return key !== '_time' && key !== '_span' && key.charAt(0) !== '_';
      }).slice(0, 6));
    }, function (error) { Health.fail($('queues'), error); });
  }

  $('stripLegend').innerHTML = legendHtml();
  $('apply').addEventListener('click', load);
  $('host').addEventListener('keydown', function (event) { if (event.key === 'Enter') load(); });
  $('allHosts').addEventListener('click', function () { $('host').value = '*'; load(); });
  $('showProblems').addEventListener('click', function () { model.view = 'problems'; paintList(); });
  $('showAll').addEventListener('click', function () { model.view = 'all'; paintList(); });

  // ---- Self-heal (unchanged behavior) ---------------------------------------------------------
  var PLAN_COLUMNS = [
    { key: 'search', label: 'Search' }, { key: 'state', label: 'State' },
    { key: 'schedule', label: 'Schedule' }, { key: 'due_in_window', label: 'Due in window' },
    { key: 'ran_in_window', label: 'Ran in window' }, { key: 'missed', label: 'Missed' },
    { key: 'latest_missed', label: 'Latest missed' }, { key: 'action', label: 'Action' },
    { key: 'note', label: 'Note' }
  ];
  var RESULT_COLUMNS = [
    { key: 'search', label: 'Search' }, { key: 'enabled', label: 'Turned on' },
    { key: 'rerun_at', label: 'Missed run' }, { key: 'status', label: 'Status' },
    { key: 'error', label: 'Error' }
  ];
  var healBtn = $('healRun');
  var healNote = $('healNote');

  function healWindow() { return $('healWindow').value; }

  function checkHeal() {
    healBtn.disabled = true;
    healNote.textContent = 'Checking the cache searches for this look-back.';
    return Health.heal({ tok_heal_window: healWindow() }).then(function (rows) {
      Health.table($('healOut'), rows, PLAN_COLUMNS);
      var pending = rows.filter(function (row) { return row.action !== 'None'; }).length;
      healBtn.disabled = pending === 0;
      healNote.textContent = pending
        ? pending + ' search(es) need attention. Heal now turns them on and runs each one that missed a run, now.'
        : 'All cache searches are on, and no scheduled run was missed in this look-back.';
    }, function (error) {
      Health.fail($('healOut'), error);
      healNote.textContent = 'The check could not run.';
    });
  }

  $('healCheck').addEventListener('click', checkHeal);
  $('healWindow').addEventListener('change', function () {
    healBtn.disabled = true;
    healNote.textContent = 'Press Check to see the searches for this look-back.';
  });
  healBtn.addEventListener('click', function () {
    var win = healWindow();
    var ok = window.confirm('Turn on the disabled cache searches and run each one that missed a run, now (look-back ' + win + ')? Alerts and every other search are left as they are.');
    if (!ok) return;
    healBtn.disabled = true;
    healNote.textContent = 'Healing. Each search is turned on, then run once.';
    Health.healRun({ tok_heal_window: win, tok_heal_confirm: 'yes' }).then(function (rows) {
      Health.table($('healDone'), rows, RESULT_COLUMNS);
      healNote.textContent = 'Done. What each search did is listed above. Checking again.';
      return checkHeal();
    }, function (error) {
      Health.fail($('healDone'), error);
      healNote.textContent = 'The heal did not start, so nothing was changed. Press Check to see the current state.';
      healBtn.disabled = false;
    });
  });

  load();
})();
