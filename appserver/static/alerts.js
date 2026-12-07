/* Alerts page: every alert this app ships, grouped by area, with its state, live results, and an AI explanation.
   Each card says when the Data Quality Agent shows the same problem. Reads run named searches only. Ask AI is the one click-only search (alert_ai); its reply is
   shown here and is not stored. Nothing on this page changes Splunk. */
(function () {
  var ALERTS = window.SplunkIQAlerts || [];
  var MAX_ROWS = 25;
  var status = {};
  var results = {};
  var errors = {};
  var replies = {};
  var running = {};
  var asking = {};
  var opened = {};

  Health.link('agent', 'data_quality_agent');
  Health.link('agent2', 'data_quality_agent');
  Health.link('reports', 'health_reports');
  Health.link('setup', 'ai_provider_setup');
  Health.link('home', 'executive_overview');

  var esc = Health.esc;

  function stateOf(alert) {
    var st = status[alert.name] || {};
    var rows = results[alert.id];
    return {
      enabled: st.enabled || 'UNKNOWN',
      lastRun: st.last_run || 'never',
      lastStatus: st.last_status || '',
      lastFired: st.last_fired || 'never',
      fired: Health.num(st.fired_7d),
      checked: rows !== undefined,
      count: rows ? rows.length : 0
    };
  }

  function windowLabel(value) {
    var map = { '-15m': 'last 15 minutes', '-60m': 'last hour', '-1h@h': 'last full hour', '-4h': 'last 4 hours', '-24h': 'last 24 hours', '@d': 'today', '-7d@h': 'last 7 days', '-8d@h': 'last 8 days', '-30d@d': 'last 30 days' };
    return map[value] || value;
  }

  function verdict(s) {
    if (s.checked && s.count) return 'HAS RESULTS';
    if (s.fired) return 'FIRED';
    if (s.checked) return 'QUIET NOW';
    return '';
  }

  function resultTable(rows) {
    if (!rows.length) return '<p class="note">The search returned nothing for this window, so the alert would not fire now.</p>';
    var cols = Object.keys(rows[0]).filter(function (k) { return k.charAt(0) !== '_'; });
    var html = '<div class="table-wrap"><table><thead><tr>';
    cols.forEach(function (c) { html += '<th>' + esc(c.replace(/_/g, ' ')) + '</th>'; });
    html += '</tr></thead><tbody>';
    rows.slice(0, 50).forEach(function (row) {
      html += '<tr>' + cols.map(function (c) {
        var v = row[c];
        return '<td>' + esc(Array.isArray(v) ? v.join(', ') : v) + '</td>';
      }).join('') + '</tr>';
    });
    html += '</tbody></table></div>';
    if (rows.length > 50) html += '<p class="note">Showing 50 of ' + rows.length + ' rows.</p>';
    return html;
  }

  function firstSentence(text) {
    var one = String(text || '').split(/\.\s/)[0].replace(/\.$/, '');
    return one.length > 170 ? one.slice(0, 167) + '…' : one;
  }

  function agentNote(alert) {
    var list = alert.agent || [];
    if (!list.length) return '';
    var link = '<a href="' + esc(Health.page('data_quality_agent')) + '">Data Quality Agent</a>';
    if (list.indexOf('*') >= 0) {
      return '<p class="alert-also">This is the ' + link + '\'s whole queue as one digest. It repeats every alert marked <b>Also in the agent</b>. Turn on this digest or those alerts, not both.</p>';
    }
    return '<p class="alert-also"><b>Also in the agent.</b> The ' + link + ' lists this same problem'
      + (list.length > 1 ? 's' : '') + ' as: ' + list.map(function (i) { return '<i>' + esc(i) + '</i>'; }).join('; ')
      + '. Use the alert to be told; use the agent to work out the fix. If you also turn on the digest, you will be told twice.</p>';
  }

  function card(alert) {
    var s = stateOf(alert);
    var v = verdict(s);
    var docs = alert.docs.map(function (d) {
      return '<a href="' + esc(d.url) + '" target="_blank" rel="noopener noreferrer">' + esc(d.title) + '</a>';
    }).join('<br>');
    var hot = s.count > 0 || s.fired > 0;
    var cls = 'alert-card' + (hot ? ' hot' : (s.enabled === 'ENABLED' ? ' on' : ''));
    var html = '<details class="' + cls + '" id="card_' + esc(alert.id) + '" data-id="' + esc(alert.id) + '"'
      + (opened[alert.id] ? ' open' : '') + '>';
    html += '<summary><span class="alert-title">' + esc(alert.title) + '</span><span class="alert-pills">'
      + (alert.agent && alert.agent.length && alert.agent[0] !== '*' ? '<span class="pill link">Also in the agent</span>' : '')
      + Health.pill(s.enabled === 'ENABLED' ? 'ON' : (s.enabled === 'DISABLED' ? 'OFF' : s.enabled)) + (v ? ' ' + Health.pill(v) : '') + '</span>'
      + '<span class="alert-sum">' + esc(firstSentence(alert.checks)) + '</span></summary>';
    html += '<div class="alert-body">';
    html += '<dl class="alert-facts">'
      + '<dt>Checks</dt><dd>' + esc(alert.checks) + '</dd>'
      + '<dt>Fires when</dt><dd>' + esc(alert.threshold) + '</dd>'
      + '<dt>Applies to</dt><dd>' + esc(alert.scope) + '</dd>'
      + '<dt>Source</dt><dd>' + docs + '</dd>'
      + '<dt>Saved search</dt><dd><code>' + esc(alert.name) + '</code> · <code>' + esc(alert.schedule) + '</code> once turned on</dd>'
      + '<dt>Last ran</dt><dd>' + esc(s.lastRun) + (s.lastStatus ? ' (' + esc(s.lastStatus) + ')' : '') + '</dd>'
      + '<dt>Last fired</dt><dd>' + esc(s.lastFired) + (s.fired ? ' · fired ' + s.fired + ' times in 7 days' : '') + '</dd>'
      + '</dl>';
    html += agentNote(alert);
    html += '<div class="alert-actions">'
      + '<button type="button" class="btn secondary" data-act="check" data-id="' + esc(alert.id) + '"' + (running[alert.id] ? ' disabled' : '') + '>'
      + (running[alert.id] ? 'Checking…' : 'Check now (' + esc(windowLabel(alert.window)) + ')') + '</button>';
    if (s.count) {
      html += ' <button type="button" class="btn" data-act="ask" data-id="' + esc(alert.id) + '"' + (asking[alert.id] ? ' disabled' : '') + '>'
        + (asking[alert.id] ? 'Asking the AI…' : 'Ask AI: cause and fix') + '</button>';
    } else if (s.fired && !s.checked) {
      html += ' <span class="note">Fired recently. Check now to load its results, then ask the AI.</span>';
    }
    html += '</div>';
    if (errors[alert.id]) html += '<p class="note error">' + esc(errors[alert.id]) + '</p>';
    if (s.checked) html += '<div class="alert-results"><div class="sub-title">Results now</div>' + resultTable(results[alert.id]) + '</div>';
    if (replies[alert.id]) html += '<div class="alert-ai"><div class="sub-title">AI assistant</div>' + replies[alert.id] + '</div>';
    html += '</div></details>';
    return html;
  }

  function visible(alert) {
    var f = document.getElementById('filter').value;
    var s = stateOf(alert);
    var q = (document.getElementById('find').value || '').toLowerCase().trim();
    if (q && (alert.title + ' ' + alert.area + ' ' + alert.checks + ' ' + (alert.agent || []).join(' ')).toLowerCase().indexOf(q) < 0) return false;
    if (f === 'results') return s.count > 0 || s.fired > 0;
    if (f === 'enabled') return s.enabled === 'ENABLED';
    if (f === 'disabled') return s.enabled !== 'ENABLED';
    return true;
  }

  function paintStats() {
    var enabled = 0, fired = 0, withRows = 0, checked = 0;
    ALERTS.forEach(function (a) {
      var s = stateOf(a);
      if (s.enabled === 'ENABLED') enabled++;
      if (s.fired) fired++;
      if (s.checked) checked++;
      if (s.count) withRows++;
    });
    Health.stats(document.getElementById('stats'), [
      { val: ALERTS.length, lbl: 'Alerts' },
      { val: enabled + ' of ' + ALERTS.length, lbl: 'Turned on', kind: enabled ? 'ok' : '' },
      { val: fired, lbl: 'Fired in 7 days', kind: fired ? 'bad' : 'ok' },
      { val: checked ? withRows : '–', lbl: 'With results now (' + checked + ' checked)', kind: withRows ? 'bad' : '' }
    ]);
  }

  function groups(list) {
    var order = [], by = {};
    list.forEach(function (a) {
      if (!by[a.area]) { by[a.area] = []; order.push(a.area); }
      by[a.area].push(a);
    });
    return order.map(function (name) { return { name: name, items: by[name] }; });
  }

  function paint() {
    paintStats();
    var shown = ALERTS.filter(visible);
    var el = document.getElementById('alerts');
    if (!ALERTS.length) { el.innerHTML = '<p class="note error">alerts_catalog.js did not load.</p>'; return; }
    el.innerHTML = shown.length ? groups(shown).map(function (g) {
      var on = g.items.filter(function (a) { return stateOf(a).enabled === 'ENABLED'; }).length;
      return '<div class="alert-group"><h3 class="group-title">' + esc(g.name)
        + '<span class="group-count">' + g.items.length + (g.items.length === 1 ? ' alert' : ' alerts') + ' · ' + on + ' turned on</span></h3>'
        + g.items.map(card).join('') + '</div>';
    }).join('') : '<p class="note">No alert matches this filter.</p>';
    Array.prototype.forEach.call(el.querySelectorAll('details.alert-card'), function (d) {
      d.addEventListener('toggle', function () { opened[d.getAttribute('data-id')] = d.open; });
    });
    Array.prototype.forEach.call(el.querySelectorAll('button[data-act]'), function (btn) {
      btn.addEventListener('click', function () {
        var alert = byId(btn.getAttribute('data-id'));
        if (!alert) return;
        opened[alert.id] = true;
        if (btn.getAttribute('data-act') === 'check') check(alert);
        else ask(alert);
      });
    });
  }

  function byId(id) {
    for (var i = 0; i < ALERTS.length; i++) if (ALERTS[i].id === id) return ALERTS[i];
    return null;
  }

  function loadStatus() {
    var note = document.getElementById('status');
    note.textContent = 'Reading alert state…';
    return Health.query('alerts_status').then(function (rows) {
      status = {};
      rows.forEach(function (row) { status[row.title] = row; });
      note.textContent = rows.length ? '' : 'No alert saved searches were found in this app. Restart Splunk or reinstall the app so the new saved searches load.';
    }, function (error) {
      note.textContent = 'Could not read alert state: ' + (error && error.message ? error.message : error);
    }).then(function () {
      paint();
      // Load results straight away for anything that fired, so the AI button is ready.
      ALERTS.forEach(function (a) { if (stateOf(a).fired && results[a.id] === undefined) check(a); });
    });
  }

  function check(alert) {
    if (running[alert.id]) return Promise.resolve();
    running[alert.id] = true;
    delete errors[alert.id];
    paint();
    return Health.query(alert.query).then(function (rows) {
      results[alert.id] = rows;
    }, function (error) {
      errors[alert.id] = 'The check could not run: ' + (error && error.message ? error.message : error);
    }).then(function () {
      running[alert.id] = false;
      paint();
    });
  }

  // tok_ai_brief may not contain | " \ ` $ or line breaks (bin/healthdash.py PARAMS).
  function clean(text) {
    return String(text === undefined || text === null ? '' : text).replace(/"/g, "'").replace(/[|\\`$\r\n]+/g, ' ').replace(/\s{2,}/g, ' ').trim();
  }

  function facts(alert) {
    var rows = results[alert.id] || [];
    var s = stateOf(alert);
    var parts = [
      'Alert: ' + alert.title + ' (saved search ' + alert.name + ').',
      'Area: ' + alert.area + '. Applies to: ' + alert.scope + '.',
      'What it checks: ' + alert.checks,
      'Threshold: ' + alert.threshold,
      'Documentation: ' + alert.docs.map(function (d) { return d.title; }).join('; ') + '.',
      'Check window: ' + windowLabel(alert.window) + '. Rows found: ' + rows.length + '. Last fired: ' + s.lastFired + '.',
      'Result rows (first ' + Math.min(rows.length, MAX_ROWS) + '):'
    ];
    var out = clean(parts.join(' '));
    rows.slice(0, MAX_ROWS).forEach(function (row, i) {
      var line = ' Row ' + (i + 1) + ': ' + Object.keys(row).filter(function (k) { return k.charAt(0) !== '_'; }).map(function (k) {
        var v = row[k];
        return k + '=' + (Array.isArray(v) ? v.join(', ') : v);
      }).join('; ') + '.';
      line = clean(line);
      if (out.length + line.length + 1 < 5900) out += ' ' + line;
    });
    return out.slice(0, 5990);
  }

  function ask(alert) {
    if (asking[alert.id] || !(results[alert.id] || []).length) return;
    asking[alert.id] = true;
    replies[alert.id] = '<p class="note">Asking the saved AI provider…</p>';
    paint();
    Health.act('alert_ai', { tok_ai_brief: facts(alert) }).then(function (rows) {
      var row = (rows && rows[0]) || {};
      if (row.status === 'replied' && row.reply && row.reply !== 'none') {
        replies[alert.id] = Health.reply(row.reply, { from_ai: [row.provider, row.model].filter(Boolean).join(' ') })
          + '<p class="note">Suggestion only. Review it before changing anything; this app applies no changes.</p>';
      } else {
        replies[alert.id] = '<p class="note error">The provider did not reply. Save an AI provider under Configure, then try again. '
          + esc(row.cleanup_error || 'No rows. The provider is off or the key is missing.') + '</p>';
      }
    }, function (error) {
      replies[alert.id] = '<p class="note error">' + esc(error && error.message ? error.message : error) + '</p>';
    }).then(function () {
      asking[alert.id] = false;
      paint();
    });
  }

  document.getElementById('filter').addEventListener('change', paint);
  document.getElementById('find').addEventListener('input', paint);
  document.getElementById('refresh').addEventListener('click', loadStatus);
  document.getElementById('checkAll').addEventListener('click', function () {
    var btn = this;
    btn.disabled = true;
    var queue = ALERTS.slice();
    function next() {
      var batch = queue.splice(0, 3);
      if (!batch.length) { btn.disabled = false; return Promise.resolve(); }
      return Promise.all(batch.map(check)).then(next);
    }
    next();
  });
  paint();
  loadStatus();
})();
