/**
 * Helm — Real-time SSE client
 * Handles: live result updates, broadcast messages, race countdown alerts
 */

(function () {
  'use strict';

  let evtSource = null;
  let reconnectTimer = null;
  let reconnectDelay = 3000;

  // Only connect when a user is signed in (page has the sidebar/nav)
  function isSignedIn() {
    return document.querySelector('form[action="/auth/logout"]') !== null;
  }

  function connect() {
    if (!isSignedIn()) return;
    if (evtSource && evtSource.readyState !== EventSource.CLOSED) return;

    evtSource = new EventSource('/sse/updates');

    evtSource.addEventListener('results_updated', function (e) {
      const data = JSON.parse(e.data);
      handleResultsUpdate(data);
    });

    evtSource.addEventListener('broadcast', function (e) {
      const data = JSON.parse(e.data);
      handleBroadcast(data);
    });

    evtSource.addEventListener('assignment_notification', function (e) {
      const data = JSON.parse(e.data);
      handleAssignmentNotification(data);
    });

    evtSource.onerror = function () {
      evtSource.close();
      // Reconnect with backoff (cap at 30s)
      reconnectDelay = Math.min(reconnectDelay * 1.5, 30000);
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(connect, reconnectDelay);
    };

    evtSource.onopen = function () {
      reconnectDelay = 3000; // reset backoff on successful connect
    };
  }

  // ── Results updated ────────────────────────────────────────────────────

  function handleResultsUpdate(data) {
    // If we're on the results page for this race, auto-reload the results table
    const path = window.location.pathname;
    if (path.includes('/races/' + data.race_id + '/results')) {
      showLiveToast('📊 Results updated for ' + data.race_name + ' — refreshing…');
      setTimeout(function () { location.reload(); }, 1500);
      return;
    }
    // Otherwise just show a subtle toast
    if (path.includes('/events/' + data.event_id)) {
      showLiveToast('📊 Results recorded for ' + data.race_name);
    }
  }

  // ── Broadcast messages ────────────────────────────────────────────────

  function handleBroadcast(data) {
    // Respect targeted broadcasts — skip if not meant for this role
    if (data.target_role) {
      const myRole = document.body.dataset.userRole || '';
      if (myRole && myRole !== data.target_role) return;
    }

    // Show the prominent banner
    const banner = document.getElementById('notification-banner');
    const text = document.getElementById('notification-text');
    if (banner && text) {
      text.textContent = data.from + ': ' + data.message;
      banner.classList.add('show');
      // Shift main content down on mobile
      setTimeout(function () {
        banner.classList.remove('show');
      }, 15000);
    }

    // Also try a browser notification
    showBrowserNotification('📢 ' + data.event_name, data.from + ': ' + data.message);

    // Audible ping (short beep using Web Audio API)
    playPing();
  }

  // ── Browser notifications ─────────────────────────────────────────────

  function showBrowserNotification(title, body) {
    if (!('Notification' in window)) return;
    if (Notification.permission !== 'granted') return;
    try {
      new Notification(title, { body: body, icon: '/static/icons/icon-192.png', badge: '/static/icons/icon-192.png' });
    } catch (e) { /* ignore */ }
  }

  // ── In-app toast ──────────────────────────────────────────────────────

  function showLiveToast(msg) {
    const existing = document.getElementById('live-toast');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.id = 'live-toast';
    toast.style.cssText = [
      'position:fixed', 'bottom:90px', 'left:50%', 'transform:translateX(-50%)',
      'z-index:9999', 'background:#0c1b33', 'color:white',
      'padding:10px 18px', 'border-radius:999px', 'font-size:13px',
      'font-weight:500', 'box-shadow:0 4px 20px rgba(0,0,0,0.3)',
      'max-width:90vw', 'text-align:center', 'pointer-events:none',
      'transition:opacity 0.4s'
    ].join(';');
    toast.textContent = msg;
    document.body.appendChild(toast);

    setTimeout(function () {
      toast.style.opacity = '0';
      setTimeout(function () { toast.remove(); }, 400);
    }, 4000);
  }

  // ── Audio ping ────────────────────────────────────────────────────────

  function playPing() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.value = 880;
      osc.type = 'sine';
      gain.gain.setValueAtTime(0.15, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);
      osc.start(ctx.currentTime);
      osc.stop(ctx.currentTime + 0.4);
    } catch (e) { /* ignore — audio not available */ }
  }

  // ── Assignment notifications ──────────────────────────────────────────

  function handleAssignmentNotification(data) {
    // Only show to the targeted user
    const myId = document.body.dataset.userId || '';
    if (!myId || String(data.target_user_id) !== myId) return;

    const icons = { assigned: '📋', removed: '🚫', updated: '✏️' };
    const icon = icons[data.type] || '📋';
    const msg = icon + ' ' + data.message;

    // Show a persistent toast (longer duration than live-results toast)
    showAssignmentToast(msg, data.type === 'removed' ? '#dc2626' : '#0c1b33');

    // Browser notification
    showBrowserNotification(icon + ' ' + data.event_name, data.message);
    playPing();

    // If the user is on My Races and their races just changed, reload after a moment
    if (data.type !== 'updated' && window.location.pathname === '/my-races') {
      setTimeout(function() { location.reload(); }, 2000);
    }
  }

  function showAssignmentToast(msg, bgColor) {
    const existing = document.getElementById('assignment-toast');
    if (existing) existing.remove();

    const toast = document.createElement('div');
    toast.id = 'assignment-toast';
    toast.style.cssText = [
      'position:fixed', 'top:70px', 'left:50%', 'transform:translateX(-50%)',
      'z-index:9999', 'background:' + (bgColor || '#0c1b33'), 'color:white',
      'padding:12px 20px', 'border-radius:1rem', 'font-size:14px',
      'font-weight:500', 'box-shadow:0 4px 24px rgba(0,0,0,0.3)',
      'max-width:90vw', 'text-align:center',
      'transition:opacity 0.4s', 'cursor:pointer'
    ].join(';');
    toast.textContent = msg;
    toast.onclick = function() { toast.remove(); };
    document.body.appendChild(toast);

    setTimeout(function () {
      toast.style.opacity = '0';
      setTimeout(function () { toast.remove(); }, 400);
    }, 8000);
  }

  // ── Race start countdown alerts ───────────────────────────────────────

  function checkRaceAlerts() {
    const now = new Date();
    document.querySelectorAll('[data-race-date][data-race-time]').forEach(function (el) {
      const d = el.dataset.raceDate;
      const t = el.dataset.raceTime;
      if (!d || !t) return;

      const raceTime = new Date(d + 'T' + t);
      const diffMin = (raceTime - now) / 60000;

      // Alert once at 15 min and once at 5 min (track with data attr)
      if (diffMin > 0 && diffMin <= 15 && !el.dataset.alerted15) {
        el.dataset.alerted15 = '1';
        const raceName = el.querySelector('h2')?.textContent?.trim() || 'A race';
        showBrowserNotification('⏱ Race starting soon', raceName + ' starts in ' + Math.round(diffMin) + ' minutes');
        playPing();
      }
      if (diffMin > 0 && diffMin <= 5 && !el.dataset.alerted5) {
        el.dataset.alerted5 = '1';
        const raceName = el.querySelector('h2')?.textContent?.trim() || 'A race';
        showBrowserNotification('🚨 Race starting in 5 minutes!', raceName);
        showLiveToast('🚨 ' + raceName + ' starts in 5 minutes!');
        playPing();
      }
    });
  }

  // ── Init ──────────────────────────────────────────────────────────────

  document.addEventListener('DOMContentLoaded', function () {
    connect();
    // Check race alerts every minute
    setInterval(checkRaceAlerts, 60000);
    checkRaceAlerts();

    // Request notification permission politely after a short delay
    if ('Notification' in window && Notification.permission === 'default') {
      setTimeout(function () {
        Notification.requestPermission();
      }, 5000);
    }
  });

  // Reconnect when tab becomes visible again
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) connect();
  });

})();
