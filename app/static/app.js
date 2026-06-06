// Register service worker
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/static/sw.js')
      .catch(err => console.warn('SW registration failed:', err));
  });
}

// Auto-dismiss flash messages after 5s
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

  // Mobile: prevent double-tap zoom — handled via touch-action CSS instead
});

// Simple loading indicator on form submit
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
