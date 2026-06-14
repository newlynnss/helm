// Register service worker
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/static/sw.js')
      .catch(err => console.warn('SW registration failed:', err));
  });
}

// ── PWA install snackbar ──────────────────────────────────────────────────
let _deferredInstallPrompt = null;

window.addEventListener('beforeinstallprompt', e => {
  e.preventDefault();
  _deferredInstallPrompt = e;

  // Only show if user hasn't dismissed it this session
  if (sessionStorage.getItem('pwa-dismissed')) return;

  const bar = document.getElementById('pwa-install-bar');
  if (!bar) return;

  // Show after a short delay so it doesn't compete with page load
  setTimeout(() => bar.classList.remove('hidden'), 2500);

  document.getElementById('pwa-install-btn').addEventListener('click', async () => {
    bar.classList.add('hidden');
    _deferredInstallPrompt.prompt();
    await _deferredInstallPrompt.userChoice;
    _deferredInstallPrompt = null;
  });

  document.getElementById('pwa-dismiss-btn').addEventListener('click', () => {
    bar.classList.add('hidden');
    sessionStorage.setItem('pwa-dismissed', '1');
  });
});

window.addEventListener('appinstalled', () => {
  const bar = document.getElementById('pwa-install-bar');
  if (bar) bar.classList.add('hidden');
  _deferredInstallPrompt = null;
});

// ── Notification permission prompt ───────────────────────────────────────
(function () {
  function maybeShowNotifPrompt() {
    if (!('Notification' in window)) return;
    if (Notification.permission !== 'default') return;
    if (localStorage.getItem('notif-dismissed')) return;

    const bar = document.getElementById('notif-prompt-bar');
    if (!bar) return;

    // Show after PWA bar might have appeared, stagger slightly
    setTimeout(() => bar.classList.remove('hidden'), 4000);

    document.getElementById('notif-enable-btn').addEventListener('click', async () => {
      bar.classList.add('hidden');
      const result = await Notification.requestPermission();
      if (result === 'granted') {
        try {
          new Notification('Notifications enabled ✓', {
            body: 'You\'ll receive alerts for race starts and broadcasts.',
            icon: '/static/icons/icon-192.png',
          });
        } catch (_) {}
      }
    });

    document.getElementById('notif-dismiss-btn').addEventListener('click', () => {
      bar.classList.add('hidden');
      localStorage.setItem('notif-dismissed', '1');
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', maybeShowNotifPrompt);
  } else {
    maybeShowNotifPrompt();
  }
})();

// ── Auto-dismiss flash messages after 5s ─────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  const flash = document.getElementById('flash-msg');
  if (flash) {
    setTimeout(() => flash.remove(), 5000);
  }

  // Confirm dangerous forms (extra safety net)
  document.querySelectorAll('form[data-confirm]').forEach(form => {
    form.addEventListener('submit', e => {
      if (!confirm(form.dataset.confirm)) e.preventDefault();
    });
  });

  // Mark active nav links based on path
  const path = window.location.pathname;
  document.querySelectorAll('a[href]').forEach(a => {
    if (a.getAttribute('href') === path) {
      a.setAttribute('aria-current', 'page');
    }
  });

  // ── Unsaved changes guard ─────────────────────────────────────────────
  // Any form with data-dirty-guard gets a beforeunload warning when modified
  const guardedForms = document.querySelectorAll('form[data-dirty-guard]');
  guardedForms.forEach(form => {
    let dirty = false;
    form.addEventListener('change', () => { dirty = true; });
    form.addEventListener('input',  () => { dirty = true; });
    form.addEventListener('submit', () => { dirty = false; }); // clean on save
    window.addEventListener('beforeunload', e => {
      if (!dirty) return;
      e.preventDefault();
      e.returnValue = 'You have unsaved changes. Leave anyway?';
    });
  });

  // ── Ctrl/Cmd+S to submit the first data-dirty-guard form on the page ──
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
      const form = document.querySelector('form[data-dirty-guard]');
      if (!form) return;
      e.preventDefault();
      form.requestSubmit();
    }
  });
});

// ── Loading indicator on form submit ─────────────────────────────────────
document.addEventListener('submit', e => {
  const btn = e.target.querySelector('button[type="submit"]');
  if (btn && !btn.dataset.noLoad) {
    btn.disabled = true;
    const orig = btn.textContent;
    btn.textContent = 'Saving…';
    // Re-enable after 8s as fallback
    setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 8000);
  }
});
