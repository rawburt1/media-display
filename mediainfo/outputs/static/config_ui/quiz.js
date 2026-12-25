'use strict';

// Dashboard > Quiz (#dashboard/quiz): the host's controls for the music quiz
// (docs/quiz.md). The password is kept in this tab's memory only. Uses
// helpers from dashboard.js and components.js, loaded before this file.

var quizPassword = null;
var quizData = null;
var quizMessage = '';
var quizBusy = false;
var quizTimer = null;
var quizRequest = 0;       // a reply to an older request is ignored
var quizYearRound = null;  // the round the typed year is for
var quizYearText = '';
var QUIZ_NEXT = ['Show year', 'Show artist', 'Show title', 'Show cover'];
var QUIZ_STEPS = ['Everything is hidden', 'Showing year', 'Showing year and artist', 'Showing year, artist and title', 'Showing everything'];

function quizOpen() { return currentSection === 'dashboard' && currentParam === 'quiz'; }

function quizCall(path, body) {
  var requestId = ++quizRequest;
  var headers = Object.assign({ 'Content-Type': 'application/json', 'X-Quiz-Password': encodeURIComponent(quizPassword) }, CSRF_HEADERS);
  var options = body ? { method: 'POST', headers: headers, body: JSON.stringify(body) } : { headers: headers };
  return apiFetch('/api/quiz/' + path, options).then(function(r) {
    return r.json().then(function(d) { d.status = r.status; return d; });
  }).then(function(d) {
    if (requestId !== quizRequest) return;
    if (d.status === 401 || d.status === 503) { quizPassword = null; quizData = null; }
    else quizData = d;
    if (d.error || body) quizMessage = d.error || '';
  }).catch(function() {
    if (requestId === quizRequest) quizMessage = 'No contact with mediainfo.';
  });
}

// Never sent again by itself: after a 409 the host sees the new state first.
function quizCommand(path, body) {
  if (quizBusy) return;
  quizBusy = true;
  quizMessage = '';
  drawQuiz();
  quizCall(path, body || {}).then(function() {
    quizBusy = false;
    drawQuiz();
    fetchHitsterSafe();
  });
}

function fetchHitsterSafe() {
  apiFetch('/api/hitster-safe').then(function(r) { return r.json(); })
    .then(function(d) { hitsterSafeEnabled = !!d.enabled; renderHitsterSafeButton(); }).catch(function() {});
}

function pollQuiz() {
  if (quizPassword === null || quizBusy) return;
  quizCall('host').then(function() { if (!quizBusy) drawQuiz(); });
}

function quizLogin(event) {
  event.preventDefault();
  quizPassword = document.getElementById('quiz-password').value;
  quizMessage = '';
  quizCall('host').then(drawQuiz);
}

function quizReveal() { quizCommand('next', { round_id: quizData.round_id, step: quizData.step }); }
function quizSaveYear() { quizCommand('year', { round_id: quizData.round_id, year: quizYearText }); }
function quizStart() { quizCommand('start', { source: document.getElementById('quiz-source').value }); }

function drawQuiz() {
  var el = document.getElementById('quiz-panel');
  if (!el) return;
  var message = '<div class="test-result' + (quizMessage ? ' show fail' : '') + '" role="status">' + esc(quizMessage) + '</div>';
  if (quizPassword === null || !quizData) {
    if (document.getElementById('quiz-password') && !quizMessage) return;
    el.innerHTML = '<form class="card" onsubmit="quizLogin(event)"><div class="row-inline"><label for="quiz-password">Quiz password</label>'
      + '<input type="password" id="quiz-password" autocomplete="off"><button class="btn small">Continue</button></div>' + message + '</form>';
    return;
  }
  var d = quizData;
  var off = quizBusy ? ' disabled' : '';
  if (!d.active) {
    el.innerHTML = '<div class="card"><div class="row-inline"><label for="quiz-source">Music from</label><select id="quiz-source">'
      + d.sources.map(function(s) { return '<option>' + esc(s) + '</option>'; }).join('') + '</select>'
      + '<button type="button" class="btn" onclick="quizStart()"' + off + '>Start quiz</button></div>' + message
      + '<p class="field-help">Starting turns on Hitster-safe mode, so no other screen shows the song.</p></div>';
    return;
  }
  if (quizYearRound !== d.round_id) {
    quizYearRound = d.round_id;
    quizYearText = d.year === null ? '' : String(d.year);
  }
  // Keep the cursor in the year field when polling redraws the page.
  var typing = document.activeElement && document.activeElement.id === 'quiz-year';
  var html = '<div class="card"><h2 class="heading-sm">' + (d.round_id ? 'Round ' + d.round : 'Waiting for a song') + '</h2>'
    + '<p>' + esc(d.round_id ? QUIZ_STEPS[d.step] : 'Play a song on ' + d.source + '.') + '</p>';
  if (d.round_id && d.step === 0) {
    html += '<div class="row-inline"><label for="quiz-year">Year (optional)</label>'
      + '<input id="quiz-year" inputmode="numeric" maxlength="4" size="5" value="' + esc(quizYearText) + '" oninput="quizYearText = this.value">'
      + '<button type="button" class="btn secondary small" onclick="quizSaveYear()"' + off + '>Save year</button>'
      + '<span class="field-help">' + (d.year === null ? 'No year yet: shown as Unknown.'
        : 'Saved: ' + d.year + (d.year_from_player ? ', from the player. It may be a later release.' : '.')) + '</span></div>';
  }
  html += '<div class="row-inline" style="margin-top:14px;">';
  if (d.round_id && d.step < 4) html += '<button type="button" class="btn" id="quiz-next" onclick="quizReveal()"' + off + '>' + QUIZ_NEXT[d.step] + '</button>';
  html += '<button type="button" class="btn secondary" onclick="quizCommand(\'hide\')"' + off + '>Hide</button>'
    + '<button type="button" class="btn secondary" onclick="quizCommand(\'stop\')"' + off + '>End quiz</button></div>' + message
    + '<p class="field-help">Music from ' + esc(d.source) + '. Hitster-safe mode stays on until you turn it off after the quiz.</p></div>';
  el.innerHTML = html;
  if (typing) {
    var year = document.getElementById('quiz-year');
    if (year) { year.focus(); year.setSelectionRange(year.value.length, year.value.length); }
  }
}

function renderQuiz() {
  document.getElementById('section-dashboard').innerHTML = dashboardSubnavHtml('quiz')
    + '<h1>Quiz</h1><p class="lede">Guess the song, one clue at a time. Open <a href="' + esc(API_PREFIX) + '/quiz" target="_blank" rel="noopener">the players’ page</a> on a TV or tablet and run the quiz from here.</p>'
    + '<div id="quiz-panel"></div>';
  quizMessage = '';
  drawQuiz();
  pollQuiz();
  if (!quizTimer) {
    quizTimer = setInterval(function() {
      if (quizOpen()) pollQuiz();
      else { clearInterval(quizTimer); quizTimer = null; quizRequest++; }
    }, 2000);
  }
}
