'use strict';

// Displays > Display mode (#displays/mode): let a few screens show music or
// films together, until set back or the app restarts. From /api/display-mode.
// Uses helpers from dashboard.js and components.js, loaded before this file.

var modeData = null;
var modePicked = {};      // "type/index" -> true, as ticked in this tab
var modeTouched = false;  // ticks not applied yet: don't replace them
var modeMessage = '';
var modeTimer = null;
var modeBusy = false;
var MODE_BUTTONS = [
  ['normal', 'Normal', 'Every screen shows what its own settings say.'],
  ['music', 'Music', 'Cover, a note with progress, song text and lyrics.'],
  ['film', 'Film', 'Poster, a genre symbol with progress, time left and description.'],
];

function modeViewOpen() { return currentSection === 'displays' && currentParam === 'mode'; }

function takeModeData(d) {
  modeData = d;
  if (modeTouched) return;
  modePicked = {};
  d.screens.forEach(function(s) { if (s.chosen) modePicked[s.type + '/' + s.instance_index] = true; });
}

function fetchDisplayMode() {
  return apiFetch('/api/display-mode').then(function(r) { return r.json(); }).then(function(d) {
    if (!modeViewOpen() || modeBusy) return;
    if (d.ok) takeModeData(d); else modeMessage = d.error;
    drawDisplayMode();
  }).catch(function() {});
}

function pickModeScreen(id, on) {
  modeTouched = true;
  if (on) modePicked[id] = true; else delete modePicked[id];
}

function applyDisplayMode(mode) {
  if (modeBusy || !modeData) return;
  modeBusy = true;
  modeMessage = '';
  drawDisplayMode();
  var members = modeData.screens.filter(function(s) { return modePicked[s.type + '/' + s.instance_index]; })
    .map(function(s) { return { type: s.type, instance_index: s.instance_index }; });
  apiFetch('/api/display-mode', {
    method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, CSRF_HEADERS),
    body: JSON.stringify({ version: modeData.version, mode: mode, members: members }),
  }).then(function(r) { return r.json(); }).then(function(d) {
    modeBusy = false;
    if (!d.ok) modeMessage = d.error || 'Could not change the mode.';
    if (d.screens) {
      // Keep the ticks after going back to normal, for next time.
      if (d.mode !== 'normal' || !d.ok) modeTouched = false;
      takeModeData(d);
    }
    drawDisplayMode();
  }).catch(function() {
    modeBusy = false;
    modeMessage = 'No contact with mediainfo.';
    drawDisplayMode();
  });
}

function drawDisplayMode() {
  var el = document.getElementById('mode-panel');
  if (!el) return;
  if (!modeData) { el.innerHTML = '<p class="field-help">' + esc(modeMessage || 'Loading…') + '</p>'; return; }
  if (!modeData.screens.length) {
    el.innerHTML = '<div class="card"><span class="field-help">None of your running screens can use a display mode. A Pixoo, an ESP32 display or the web display can.</span></div>';
    return;
  }
  el.innerHTML = '<div class="card"><h2 class="heading-sm">Screens</h2>'
    + modeData.screens.map(function(s) {
      var id = s.type + '/' + s.instance_index;
      return '<label class="mode-screen"><input type="checkbox"' + (modePicked[id] ? ' checked' : '')
        + ' onchange="pickModeScreen(\'' + esc(id) + '\', this.checked)"> ' + esc(s.name)
        + (s.chosen ? ' <span class="badge b-connected">In use</span>' : '') + '</label>';
    }).join('')
    + '<h2 class="heading-sm" style="margin-top:16px;">Mode</h2><div class="row-inline">'
    + MODE_BUTTONS.map(function(m) {
      var active = modeData.mode === m[0];
      return '<button type="button" class="btn ' + (active ? '' : 'secondary') + '" aria-pressed="' + active + '"'
        + (modeBusy ? ' disabled' : '') + ' title="' + esc(m[2]) + '" onclick="applyDisplayMode(\'' + m[0] + '\')">' + m[1] + '</button>';
    }).join('') + '</div>'
    + '<div class="test-result' + (modeMessage ? ' show fail' : '') + '" role="status">' + esc(modeMessage) + '</div>'
    + (modeData.reason ? '<p class="field-help">' + esc(modeData.reason) + '</p>' : '')
    + '<p class="field-help">' + MODE_BUTTONS.map(function(m) { return '<strong>' + m[1] + ':</strong> ' + esc(m[2]); }).join('<br>') + '</p></div>';
}

function renderDisplayMode() {
  document.getElementById('section-displays').innerHTML = displaysSubnavHtml('mode')
    + '<h1>Display mode</h1><p class="lede">Let a few screens complement each other while music or a film plays. This is temporary: it isn’t saved, and a restart goes back to normal. Schedules, filters and Hitster-safe mode still apply.</p>'
    + '<div id="mode-panel" aria-live="polite"></div>';
  modeMessage = '';
  modeTouched = false;
  drawDisplayMode();
  fetchDisplayMode();
  if (!modeTimer) {
    modeTimer = setInterval(function() {
      if (modeViewOpen()) fetchDisplayMode();
      else { clearInterval(modeTimer); modeTimer = null; }
    }, 5000);
  }
}
