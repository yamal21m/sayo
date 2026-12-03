/* SAYO 서비스 워커 등록 + 새 버전 자동 적용
   새 sw.js 가 활성화되면 화면을 한 번만 새로 띄워 index.html·style.css·app.js 를 같은 버전으로 맞춘다.
   - sessionStorage 쿨다운(10초): 새로 띄운 직후 또 업데이트가 감지돼도 두 번 새로 띄우지 않는다(무한 새로고침 방지)
   - 입력 중이거나 화면이 꺼져 있으면 손을 뗀 뒤에 새로 띄운다 */
if ('serviceWorker' in navigator) {
  var RELOAD_KEY = 'sayo:sw-reloaded-at';
  var pending = false;
  var retryTimer = null;
  var lastInputAt = 0;

  function typingNow() {
    var el = document.activeElement;
    if (!el) return false;
    var tag = (el.tagName || '').toUpperCase();
    var field = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable === true;
  /* 칸에 포커스만 놓여 있어도 새로고침이 영영 미뤄지지 않도록, 최근 3초 안에 실제로 입력했을 때만 '입력 중'으로 본다 */
  return field && (Date.now() - lastInputAt < 3000);
  }

  function reloadOnce() {
    try {
      var last = Number(sessionStorage.getItem(RELOAD_KEY) || 0);
      if (Date.now() - last < 10000) return;
      sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
    } catch (e) { return; }
    if (retryTimer) clearInterval(retryTimer);
    location.reload();
  }

  function tryReload() {
    if (!pending) return;
    if (document.hidden || typingNow()) return;
    pending = false;
    reloadOnce();
  }

  /* 입력이 멈추면 이어서 새로 띄우도록 주기적으로 다시 확인한다 */
  function schedulePending() {
    if (!pending) {
      pending = true;
      setTimeout(tryReload, 1200);
    }
    if (retryTimer) clearInterval(retryTimer);
    retryTimer = setInterval(tryReload, 3000);
  }

  var hadController = !!navigator.serviceWorker.controller;
  navigator.serviceWorker.addEventListener('controllerchange', function () {
    /* 첫 설치(제어자 없음 → claim)는 새로 띄우지 않는다 */
    if (!hadController) return;
    schedulePending();
  });

  /* 실제로 입력이 있었는지만 기록한다(포커스만으로는 입력 중으로 보지 않는다) */
  document.addEventListener('keydown', function () { lastInputAt = Date.now(); }, true);
  document.addEventListener('input', function () { lastInputAt = Date.now(); }, true);
  document.addEventListener('focusout', function () { setTimeout(tryReload, 600); });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) return;
    tryReload();
    /* 화면에 돌아왔을 때 새 배포본이 있는지 확인한다 */
    navigator.serviceWorker.getRegistration().then(function (reg) {
      if (reg && reg.update) reg.update().catch(function () {});
    }).catch(function () {});
  });

  window.addEventListener('load', function () {
    navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).then(function (reg) {
      if (reg && reg.update) reg.update().catch(function () {});
    }).catch(function () { /* 등록 실패해도 웹 화면은 그대로 동작 */ });
  });
}
