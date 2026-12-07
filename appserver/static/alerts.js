/* Alerts page: every alert this app ships, grouped by area, with its state, live results, and an AI explanation.
   Each card says when the Data Quality Agent shows the same problem. Reads run named searches only. Ask AI is the one click-only search (alert_ai); its reply is
   shown here and is not stored. The Turn on and Turn off buttons are the only writes: they change one alert's schedule flag after a confirm, and never an alert action. */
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
  var switching = {};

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

  // The card state. Colour is never the only signal: each state has its own dot shape and a text label.
  //   issue   the check returns rows now. Red for error and severe alerts, amber for warning alerts.
  //   recent  fired in the last 7 days; clear now, or not checked yet.
  //   clear   checked just now and nothing is returned.
  //   failed  the check could not run, so the card says so instead of looking fine.
  var SEVERITY = { '3': 'Warning', '4': 'Error', '5': 'Severe' };

  function severityName(alert) { return SEVERITY[String(alert.severity)] || 'Warning'; }

  function cardState(alert) {
    var s = stateOf(alert);
    if (s.checked && s.count) {
      var warn = Number(alert.severity) <= 3;
      return { cls: warn ? 'issue warn' : 'issue bad', kind: warn ? 'late' : 'down', issue: true,
        label: s.count + (s.count === 1 ? ' finding' : ' findings') + ' now · ' + severityName(alert) };
    }
    if (errors[alert.id]) return { cls: 'failed', kind: 'off', label: 'Check failed' };
    if (s.fired) {
      return { cls: 'recent', kind: 'low', recent: true,
        label: (s.checked ? 'Clear now · ' : '') + 'fired ' + s.fired + (s.fired === 1 ? ' time' : ' times') + ' in 7 days' };
    }
    if (s.checked) return { cls: 'clear', kind: 'use', label: 'Clear now' };
    return { cls: '', kind: '', label: '' };
  }

  // Who is affected: the first few names from the result rows, so the card says more than a count.
  function affects(rows) {
    var keys = ['host', 'index', 'token_label', 'token', 'entity', 'area', 'source', 'sourcetype', 'app', 'name'];
    var first = (rows || [])[0] || {};
    var key = keys.filter(function (k) { return first[k] !== undefined && first[k] !== ''; })[0];
    if (!key) return '';
    var seen = [];
    rows.forEach(function (row) {
      var v = row[key];
      v = Array.isArray(v) ? v.join(', ') : String(v === undefined || v === null ? '' : v);
      if (v && seen.indexOf(v) < 0) seen.push(v);
    });
    var shown = seen.slice(0, 3).join(', ');
    return 'Affects ' + key.replace(/_/g, ' ') + ': ' + shown + (seen.length > 3 ? ' and ' + (seen.length - 3) + ' more' : '');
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

  function switchButton(alert, s) {
    var on = s.enabled === 'ENABLED';
    var busy = switching[alert.id];
    return '<button type="button" class="btn' + (on ? ' secondary' : '') + '" data-act="' + (on ? 'off' : 'on') + '" data-id="' + esc(alert.id) + '"'
      + (busy || s.enabled === 'UNKNOWN' ? ' disabled' : '') + '>'
      + (busy ? (on ? 'Turning off…' : 'Turning on…') : (on ? 'Turn off' : 'Turn on')) + '</button>';
  }

  function card(alert) {
    var s = stateOf(alert);
    var st = cardState(alert);
    var docs = alert.docs.map(function (d) {
      return '<a href="' + esc(d.url) + '" target="_blank" rel="noopener noreferrer">' + esc(d.title) + '</a>';
    }).join('<br>');
    var cls = 'alert-card' + (st.cls ? ' ' + st.cls : '');
    var html = '<details class="' + cls + '" id="card_' + esc(alert.id) + '" data-id="' + esc(alert.id) + '"'
      + (opened[alert.id] ? ' open' : '') + '>';
    html += '<summary><span class="alert-title">' + esc(alert.title) + '</span><span class="alert-pills">'
      + (st.kind ? Health.chip(st.kind, st.label) : '')
      + (alert.agent && alert.agent.length && alert.agent[0] !== '*' ? '<span class="pill link">Also in the agent</span>' : '')
      + Health.pill(s.enabled === 'ENABLED' ? 'ON' : (s.enabled === 'DISABLED' ? 'OFF' : s.enabled)) + '</span>'
      + '<span class="alert-sum">' + esc(firstSentence(alert.checks)) + '</span>'
      + (st.issue ? '<span class="alert-affects">' + esc(affects(results[alert.id])) + '</span>' : '') + '</summary>';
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
      + switchButton(alert, s) + ' '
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
    if (f === 'issues') return cardState(alert).issue;
    if (f === 'results') return s.count > 0 || s.fired > 0;
    if (f === 'enabled') return s.enabled === 'ENABLED';
    if (f === 'disabled') return s.enabled !== 'ENABLED';
    return true;
  }

  // The answer first: does anything need a person right now, and which alerts.
  function paintVerdict() {
    var el = document.getElementById('alertVerdict');
    if (!el) return;
    var issues = ALERTS.filter(function (a) { return cardState(a).issue; });
    var checked = ALERTS.filter(function (a) { return stateOf(a).checked; }).length;
    var failed = ALERTS.filter(function (a) { return errors[a.id]; }).length;
    var severe = issues.some(function (a) { return Number(a.severity) >= 4; });
    var tone, head, body = '';
    if (issues.length) {
      tone = severe ? 'bad' : 'warn';
      head = issues.length + (issues.length === 1 ? ' alert has' : ' alerts have') + ' findings right now.';
      body = '<p class="jumps">' + issues.map(function (a) {
        var st = cardState(a);
        return '<button type="button" class="jump ' + st.cls.replace('issue ', '') + '" data-jump="' + esc(a.id) + '">' + Health.dot(st.kind) + esc(a.title) + '</button>';
      }).join('') + '</p>';
    } else if (!checked) {
      tone = '';
      head = 'Not checked yet.';
      body = '<p>Alerts that fired in the last 7 days are checked for you. Press <b>Check all now</b> to look at the rest.</p>';
    } else if (checked < ALERTS.length) {
      tone = 'ok';
      head = 'No findings in the ' + checked + (checked === 1 ? ' alert' : ' alerts') + ' checked so far.';
      body = '<p>' + (ALERTS.length - checked) + ' not checked yet. Press <b>Check all now</b> to look at them.</p>';
    } else {
      tone = 'ok';
      head = 'All ' + ALERTS.length + ' alerts checked. Nothing is firing now.';
    }
    if (failed) body += '<p>' + failed + ' check' + (failed === 1 ? '' : 's') + ' could not run. Open the card marked <b>Check failed</b> for the reason.</p>';
    el.innerHTML = '<div class="verdict ' + tone + '" role="status"><p><b>' + esc(head) + '</b></p>' + body + '</div>';
    Array.prototype.forEach.call(el.querySelectorAll('[data-jump]'), function (btn) {
      btn.addEventListener('click', function () { jumpTo(btn.getAttribute('data-jump')); });
    });
  }

  function jumpTo(id) {
    var alert = byId(id);
    if (!alert) return;
    if (!visible(alert)) {
      document.getElementById('filter').value = 'all';
      document.getElementById('find').value = '';
    }
    opened[id] = true;
    paint();
    var card = document.getElementById('card_' + id);
    if (card && card.scrollIntoView) card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  function paintStats() {
    paintVerdict();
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
      var hit = g.items.filter(function (a) { return cardState(a).issue; });
      var bad = hit.length;
      var flagKind = hit.some(function (a) { return Number(a.severity) >= 4; }) ? 'down' : 'late';
      return '<div class="alert-group"><h3 class="group-title">' + esc(g.name)
        + '<span class="group-count">' + g.items.length + (g.items.length === 1 ? ' alert' : ' alerts') + ' · ' + on + ' turned on</span>'
        + (bad ? '<span class="group-flag">' + Health.chip(flagKind, bad + ' with findings') + '</span>' : '') + '</h3>'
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
        var act = btn.getAttribute('data-act');
        if (act === 'check') check(alert);
        else if (act === 'on' || act === 'off') setAlert(alert, act, true);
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

  // Turn an alert on or off. The server checks the name against this app's alerts, so a changed page cannot reach other searches.
  // Alerts ship with no email or other action, so on its own turning one on only schedules the check.
  function setAlert(alert, state, ask) {
    if (switching[alert.id]) return Promise.resolve(false);
    if (ask && !window.confirm((state === 'on' ? 'Turn on "' : 'Turn off "') + alert.title + '"?\n\n'
      + (state === 'on'
        ? 'It will run on its schedule (' + alert.schedule + '). It sends no email until you add an alert action in Splunk Web. Findings are listed under Activity > Triggered Alerts.'
        : 'It stops running on its schedule. Its search and settings stay as they are.'))) return Promise.resolve(false);
    switching[alert.id] = true;
    delete errors[alert.id];
    paint();
    return Health.alertSwitch({ tok_alert_name: alert.name, tok_alert_state: state, tok_alert_confirm: 'yes' }).then(function () {
      status[alert.name] = Object.assign({}, status[alert.name] || {}, { title: alert.name, enabled: state === 'on' ? 'ENABLED' : 'DISABLED' });
      return true;
    }, function (error) {
      errors[alert.id] = 'Could not turn ' + state + ' this alert: ' + (error && error.message ? error.message : error)
        + '. Changing an alert needs a role that can edit this app\'s saved searches.';
      return false;
    }).then(function (done) {
      switching[alert.id] = false;
      paint();
      return done;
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
  // Turn on every alert that is off, except the digest. The digest repeats the other alerts, so both on would tell you twice.
  document.getElementById('turnOnAll').addEventListener('click', function () {
    var btn = this;
    var todo = ALERTS.filter(function (a) { return stateOf(a).enabled === 'DISABLED' && (a.agent || []).indexOf('*') < 0; });
    if (!todo.length) { document.getElementById('status').textContent = 'Every alert except the digest is already on.'; return; }
    if (!window.confirm('Turn on ' + todo.length + ' alert' + (todo.length === 1 ? '' : 's') + '?\n\nEach runs on its own schedule. None sends email until you add an alert action in Splunk Web. The digest stays off because it repeats the others.')) return;
    btn.disabled = true;
    var done = 0, failed = 0;
    function next() {
      var a = todo.shift();
      if (!a) {
        btn.disabled = false;
        document.getElementById('status').textContent = 'Turned on ' + done + (failed ? '; ' + failed + ' could not be changed (open the card for the reason)' : '') + '.';
        return Promise.resolve();
      }
      return setAlert(a, 'on', false).then(function (ok) { if (ok) done++; else failed++; return next(); });
    }
    next();
  });
  paint();
  loadStatus();
})();
