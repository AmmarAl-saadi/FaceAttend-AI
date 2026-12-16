// FaceAttend — Dashboard JavaScript

document.addEventListener('DOMContentLoaded', () => {

  // ── Sidebar toggle (mobile) ───────────────────────────────────
  const sidebar = document.getElementById('sidebar');
  let overlay = document.querySelector('.sidebar-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.className = 'sidebar-overlay';
    document.body.appendChild(overlay);
  }

  function closeSidebar() {
    sidebar?.classList.remove('open');
    overlay.classList.remove('active');
  }

  function openSidebar() {
    sidebar?.classList.add('open');
    overlay.classList.add('active');
  }

  overlay.addEventListener('click', closeSidebar);

  const toggleBtn = document.getElementById('sidebarToggle');
  toggleBtn?.addEventListener('click', (e) => {
    e.stopPropagation();
    const isOpen = sidebar?.classList.contains('open');
    if (isOpen) {
      closeSidebar();
    } else {
      openSidebar();
    }
  });

  const closeBtn = document.getElementById('sidebarCloseBtn');
  closeBtn?.addEventListener('click', (e) => {
    e.stopPropagation();
    closeSidebar();
  });

  // Close sidebar on mobile when navigating a link
  sidebar?.querySelectorAll('.nav-item').forEach(link => {
    link.addEventListener('click', () => {
      if (window.innerWidth <= 992) {
        closeSidebar();
      }
    });
  });

  // ── Auto-dismiss alerts after 5 seconds ──────────────────────
  document.querySelectorAll('.alert').forEach(alert => {
    setTimeout(() => {
      alert.style.transition = 'opacity 0.5s ease, margin 0.5s ease, padding 0.5s ease, height 0.5s ease';
      alert.style.opacity = '0';
      alert.style.marginTop = '0';
      alert.style.paddingTop = '0';
      alert.style.paddingBottom = '0';
      setTimeout(() => alert.remove(), 500);
    }, 5000);
  });

  // ── Animate stat counters ────────────────────────────────────
  document.querySelectorAll('.stat-value[data-count]').forEach(el => {
    const target = parseInt(el.getAttribute('data-count'), 10);
    if (isNaN(target)) return;
    let current = 0;
    const duration = 800;
    const step = target / (duration / 16);
    const timer = setInterval(() => {
      current = Math.min(current + step, target);
      el.textContent = Math.round(current);
      if (current >= target) clearInterval(timer);
    }, 16);
  });

  // ── File upload drag-and-drop enhancement ────────────────────
  document.querySelectorAll('.upload-zone').forEach(zone => {
    zone.addEventListener('dragover', e => {
      e.preventDefault();
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
    zone.addEventListener('drop', e => {
      e.preventDefault();
      zone.classList.remove('drag-over');
      const input = zone.querySelector('input[type="file"]');
      if (input && e.dataTransfer.files.length) {
        // Transfer files to input
        const dt = new DataTransfer();
        Array.from(e.dataTransfer.files).forEach(f => dt.items.add(f));
        input.files = dt.files;
        input.dispatchEvent(new Event('change'));
      }
    });

    // Preview selected file names
    const input = zone.querySelector('input[type="file"]');
    const hint = zone.querySelector('.upload-hint');
    input?.addEventListener('change', () => {
      if (!hint) return;
      const files = Array.from(input.files);
      if (files.length === 0) {
        hint.textContent = 'JPG, PNG — max 5 MB each';
      } else {
        hint.textContent = files.map(f => f.name).join(', ');
        hint.style.color = 'var(--accent-light)';
      }
    });
  });

  // ── Hours bar animation ──────────────────────────────────────
  document.querySelectorAll('.hours-fill[data-width]').forEach(bar => {
    const width = parseFloat(bar.getAttribute('data-width'));
    setTimeout(() => {
      bar.style.width = Math.min(width, 100) + '%';
    }, 200);
  });

  // ── Confirm destructive actions ──────────────────────────────
  document.querySelectorAll('[data-confirm]').forEach(el => {
    el.addEventListener('click', e => {
      const msg = el.getAttribute('data-confirm') || 'Are you sure?';
      if (!confirm(msg)) {
        e.preventDefault();
        e.stopPropagation();
      }
    });
  });

  // ── Tooltip on confidence score ──────────────────────────────
  document.querySelectorAll('[data-tooltip]').forEach(el => {
    el.setAttribute('title', el.getAttribute('data-tooltip'));
  });

});
