/* Eventra client-side UI interactions */

document.addEventListener("DOMContentLoaded", function () {
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  const menuBtn = document.getElementById("mobileMenuBtn");
  const closeBtn = document.getElementById("sidebarCloseBtn");

  function setSidebarOpen(isOpen) {
    if (!sidebar || !backdrop || !menuBtn) return;
    sidebar.classList.toggle("open", isOpen);
    backdrop.classList.toggle("open", isOpen);
    menuBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
  }

  if (menuBtn) {
    menuBtn.addEventListener("click", function () {
      const currentlyOpen = sidebar && sidebar.classList.contains("open");
      setSidebarOpen(!currentlyOpen);
    });
  }

  if (closeBtn) {
    closeBtn.addEventListener("click", function () {
      setSidebarOpen(false);
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", function () {
      setSidebarOpen(false);
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      setSidebarOpen(false);
    }
  });

  // Dismissible flash alerts
  document.querySelectorAll(".alert-close").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const alertBox = btn.closest(".alert");
      if (alertBox) {
        alertBox.remove();
      }
    });
  });

  // Confirmation dialogs for destructive or state-changing forms
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      const msg = form.getAttribute("data-confirm");
      if (msg && !window.confirm(msg)) {
        event.preventDefault();
      }
    });
  });

  // Bulk attendance selection helpers (Mark All Present / Absent)
  document.querySelectorAll("[data-mark-all]").forEach(function (button) {
    button.addEventListener("click", function () {
      const targetStatus = button.getAttribute("data-mark-all");
      document
        .querySelectorAll('input[type="radio"][data-attendance-radio]')
        .forEach(function (radio) {
          if (radio.value === targetStatus) {
            radio.checked = true;
          }
        });
    });
  });

  // Live password confirmation feedback (non-blocking helper alongside server validation)
  const passwordInput = document.getElementById("password");
  const confirmInput = document.getElementById("confirm_password");
  const matchHint = document.getElementById("passwordMatchHint");

  if (passwordInput && confirmInput && matchHint) {
    const updateMatchHint = function () {
      if (!confirmInput.value) {
        matchHint.textContent = "";
        return;
      }
      if (passwordInput.value === confirmInput.value) {
        matchHint.textContent = "Passwords match.";
        matchHint.style.color = "#16A34A";
      } else {
        matchHint.textContent = "Passwords do not match.";
        matchHint.style.color = "#DC2626";
      }
    };
    passwordInput.addEventListener("input", updateMatchHint);
    confirmInput.addEventListener("input", updateMatchHint);
  }
});

(function () {
  document.addEventListener("click", function (event) {
    var toggleBtn = event.target.closest("[data-password-toggle]");
    if (!toggleBtn) {
      return;
    }
    var targetId = toggleBtn.getAttribute("data-password-toggle");
    var input = targetId ? document.getElementById(targetId) : null;
    if (!input) {
      return;
    }
    var reveal = input.type === "password";
    input.type = reveal ? "text" : "password";
    toggleBtn.setAttribute("aria-pressed", reveal ? "true" : "false");
    toggleBtn.setAttribute(
      "aria-label",
      reveal ? "Hide password" : "Show password"
    );
    toggleBtn.textContent = reveal ? "Hide" : "Show";
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.matches || !form.matches("form[data-prevent-double-submit]")) {
      return;
    }
    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "true";
    var submitBtn = form.querySelector('button[type="submit"]');
    if (submitBtn) {
      submitBtn.dataset.originalText = submitBtn.textContent;
      submitBtn.setAttribute("aria-busy", "true");
      submitBtn.textContent = "Please wait...";
    }
  });

  window.addEventListener("pageshow", function () {
    document
      .querySelectorAll("form[data-prevent-double-submit]")
      .forEach(function (form) {
        delete form.dataset.submitting;
        var submitBtn = form.querySelector('button[type="submit"]');
        if (submitBtn && submitBtn.dataset.originalText) {
          submitBtn.textContent = submitBtn.dataset.originalText;
          submitBtn.removeAttribute("aria-busy");
        }
      });
  });
})();
