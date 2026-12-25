'use strict';

// Dashboard > Test mode (#dashboard/test): steps through made-up situations
// from /api/simulation. The step and timer live in this tab only, and
// nothing here reaches a real screen. Uses helpers from dashboard.js and
// components.js, loaded before this file.

var SIM_STEP_MS = 4000;
var simStep = 1;
var simData = null;
var simError = '';
var simPlaying = false;
var simTimer = null;
var simAbort = null;

function simulationOpen() { return currentSection === 'dashboard' && currentParam === 'test'; }

// Cancel the timer and any reply still on its way.
function stopSimulation() {
  simPlaying = false;
  if (simTimer) { clearTimeout(simTimer); simTimer = null; }
  if (simAbort) { simAbort.abort(); simAbort = null; }
}

function closeSimulation() {
  stopSimulation();
  location.hash = 'dashboard';
}

function goToSimulationStep(step) {
  if (simTimer) { clearTimeout(simTimer); simTimer = null; }
  if (simAbort) simAbort.abort();
  var abort = simAbort = new AbortController();
  simStep = step;
  apiFetch('/api/simulation?scenario=demo&step=' + step, { signal: abort.signal }).then(function(r) {
    return r.json();
  }).then(function(d) {
    if (abort !== simAbort || !simulationOpen()) return;
    simAbort = null;
    simData = d.ok ? d : null;
    simError = d.ok ? '' : d.error;
    if (!d.ok || d.step === d.steps) simPlaying = false;
    drawSimulation();
    if (simPlaying) simTimer = setTimeout(function() { goToSimulationStep(simStep + 1); }, SIM_STEP_MS);
  }).catch(function() {
    if (abort !== simAbort) return;
    stopSimulation();
    simData = null;
    simError = 'No contact with mediainfo. Try Start over.';
    drawSimulation();
  });
}

function toggleSimulationPlay() {
  if (simPlaying) { stopSimulation(); drawSimulation(); return; }
  simPlaying = true;
  goToSimulationStep(simData && simStep < simData.steps ? simStep + 1 : 1);
}

function moveSimulation(delta) {
  stopSimulation();
  goToSimulationStep(simStep + delta);
}

function restartSimulation() {
  stopSimulation();
  goToSimulationStep(1);
}

function simulationScreenHtml(s) {
  var text = screenDiagnosis(s.diagnostics);
  return '<div class="sim-screen"><div class="sim-picture">'
    + (s.image ? '<img alt="" src="data:image/png;base64,' + s.image + '">' : '<span>' + esc(s.text || 'No picture') + '</span>')
    + '</div><strong>' + esc(s.name) + '</strong> <span class="badge ' + text[1] + '">' + esc(text[0]) + '</span>'
    + '<div class="field-help">' + esc(text[2]) + '</div></div>';
}

function drawSimulation() {
  var el = document.getElementById('sim-body');
  if (!el) return;
  var last = simData ? simData.steps : 5;
  document.getElementById('sim-prev').disabled = simStep <= 1;
  document.getElementById('sim-next').disabled = simStep >= last;
  var play = document.getElementById('sim-play');
  play.textContent = simPlaying ? 'Pause' : 'Play';
  play.setAttribute('aria-pressed', String(simPlaying));
  if (!simData) {
    el.innerHTML = '<p class="field-help">' + esc(simError || 'Loading…') + '</p>';
    return;
  }
  var d = simData;
  var progress = d.item.progress == null ? '' : ' · ' + Math.round(d.item.progress * 100) + ' % played';
  el.innerHTML = '<h2 class="heading-sm">Step ' + d.step + ' of ' + d.steps + ': ' + esc(d.title) + '</h2>'
    + '<p>' + esc(d.expect) + '</p>'
    + '<p class="field-help">' + esc(d.item.source) + ' · ' + esc(d.item.media_type) + ' · '
    + esc([d.item.title, d.item.subtitle].concat(d.item.genres).filter(Boolean).join(' - ')) + esc(progress)
    + (d.new_item ? ' · new item' : ' · same item as before') + '</p>'
    + '<div class="sim-screens">' + d.screens.map(simulationScreenHtml).join('') + '</div>';
}

function renderSimulation() {
  document.getElementById('section-dashboard').innerHTML = dashboardSubnavHtml('test')
    + '<h1>Test mode</h1><p class="lede">Every screen and result here is simulated. Your real screens, history and settings aren’t touched.</p>'
    + '<div class="card"><div class="row-inline" style="margin-bottom:14px;">'
    + '<button type="button" class="btn secondary small" id="sim-prev" onclick="moveSimulation(-1)">Previous</button>'
    + '<button type="button" class="btn small" id="sim-play" onclick="toggleSimulationPlay()">Play</button>'
    + '<button type="button" class="btn secondary small" id="sim-next" onclick="moveSimulation(1)">Next</button>'
    + '<button type="button" class="btn secondary small" onclick="restartSimulation()">Start over</button>'
    + '<button type="button" class="btn secondary small" onclick="closeSimulation()">Close</button>'
    + '</div><div id="sim-body" aria-live="polite"></div></div>';
  simData = null;
  simError = '';
  drawSimulation();
  restartSimulation();
}
