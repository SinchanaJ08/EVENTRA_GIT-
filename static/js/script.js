/* Eventra Interactive Motion, Sliders, Charts, Modals & Core UI Engine */

(function () {
  "use strict";

  var prefersReducedMotion =
    window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  document.addEventListener("DOMContentLoaded", function () {
    initPageLoader();
    initSidebarControls();
    initNotificationMenu();
    initAlerts();
    initConfirmModal();
    initPassModal();
    initRevealAnimations();
    initScrollProgress();
    initCounters();
    initCardTilt();
    initCardSpotlights();
    initButtonRipples();
    initLoginPortalEffects();
    initParallaxOrbs();
    initViewToggle();
    initAttendanceHelpers();
    initPasswordHelpers();
    initEventCoverEditor();
    initSwipers();
    initCharts();
    initBookingConfetti();
  });

  function initSidebarControls() {
    var sidebar = document.getElementById("appSidebar");
    var backdrop = document.getElementById("sidebarBackdrop");
    var menuBtn = document.getElementById("mobileMenuBtn");
    var closeBtn = document.getElementById("sidebarCloseBtn");
    var collapseBtn = document.getElementById("sidebarCollapseBtn");

    function setSidebarOpen(isOpen) {
      if (!sidebar || !backdrop || !menuBtn) return;
      sidebar.classList.toggle("open", isOpen);
      backdrop.classList.toggle("open", isOpen);
      menuBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    }

    if (menuBtn) {
      menuBtn.addEventListener("click", function () {
        var currentlyOpen = sidebar && sidebar.classList.contains("open");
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

    window.addEventListener("resize", function () {
      if (window.innerWidth <= 820) {
        setSidebarOpen(false);
      }
    });

    if (collapseBtn && sidebar) {
      try {
        if (
          window.innerWidth > 820 &&
          window.localStorage.getItem("eventraSidebarCollapsed") === "1"
        ) {
          document.body.classList.add("sidebar-collapsed");
          collapseBtn.setAttribute("aria-expanded", "false");
        }
      } catch (e) {}

      collapseBtn.addEventListener("click", function () {
        var collapsed = document.body.classList.toggle("sidebar-collapsed");
        collapseBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
        try {
          window.localStorage.setItem(
            "eventraSidebarCollapsed",
            collapsed ? "1" : "0"
          );
        } catch (e) {}
      });
    }
  }

  function initNotificationMenu() {
    var toggle = document.querySelector("[data-notif-toggle]");
    var dropdown = document.getElementById("notifDropdown");
    if (!toggle || !dropdown) return;

    toggle.addEventListener("click", function (e) {
      e.stopPropagation();
      var open = dropdown.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });

    document.addEventListener("click", function (e) {
      if (!dropdown.contains(e.target) && e.target !== toggle) {
        dropdown.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        dropdown.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  function initAlerts() {
    document.querySelectorAll(".alert-close").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var box = btn.closest(".alert");
        if (box) box.remove();
      });
    });
  }

  function initConfirmModal() {
    var modal = document.getElementById("confirmActionModal");
    var msgEl = document.getElementById("confirmActionMessage");
    var okBtn = document.getElementById("confirmActionProceed");
    var cancelBtn = document.getElementById("confirmActionCancel");
    var activeForm = null;

    if (!modal || !msgEl || !okBtn || !cancelBtn) {
      document.querySelectorAll("form[data-confirm]").forEach(function (form) {
        form.addEventListener("submit", function (event) {
          var msg = form.getAttribute("data-confirm");
          if (msg && !window.confirm(msg)) event.preventDefault();
        });
      });
      return;
    }

    function closeConfirm() {
      modal.classList.remove("open");
      modal.setAttribute("aria-hidden", "true");
      activeForm = null;
    }

    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        if (form.dataset.confirmed === "true") return;
        var msg = form.getAttribute("data-confirm");
        if (!msg) return;
        event.preventDefault();
        activeForm = form;
        msgEl.textContent = msg;
        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
        okBtn.focus();
      });
    });

    okBtn.addEventListener("click", function () {
      if (!activeForm) return;
      var formToSubmit = activeForm;
      formToSubmit.dataset.confirmed = "true";
      closeConfirm();
      if (typeof window.__eventraStartLoader === "function") {
        window.__eventraStartLoader("Processing...");
      }
      formToSubmit.submit();
    });

    cancelBtn.addEventListener("click", closeConfirm);
    modal.addEventListener("click", function (e) {
      if (e.target === modal) closeConfirm();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && modal.classList.contains("open")) {
        closeConfirm();
      }
    });
  }

  function initPassModal() {
    var modal = document.getElementById("ticketPassModal");
    if (!modal) return;
    var titleEl = document.getElementById("passEventTitle");
    var metaEl = document.getElementById("passEventMeta");
    var holderEl = document.getElementById("passHolderInfo");
    var codeEl = document.getElementById("passVerificationCode");
    var qrTarget = document.getElementById("passQrContainer");
    var closeBtn = document.getElementById("closePassModalBtn");

    function closePass() {
      modal.classList.remove("open");
      modal.setAttribute("aria-hidden", "true");
    }

    document.querySelectorAll("[data-open-pass]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var title = btn.getAttribute("data-pass-title") || "Event Pass";
        var meta = btn.getAttribute("data-pass-meta") || "";
        var holder = btn.getAttribute("data-pass-holder") || "";
        var code = btn.getAttribute("data-pass-code") || "EVENTRA-PASS";
        if (titleEl) titleEl.textContent = title;
        if (metaEl) metaEl.textContent = meta;
        if (holderEl) holderEl.textContent = holder;
        if (codeEl) codeEl.textContent = code;
        renderQrInto(qrTarget, code);
        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
        if (closeBtn) closeBtn.focus();
      });
    });

    if (closeBtn) closeBtn.addEventListener("click", closePass);
    modal.addEventListener("click", function (e) {
      if (e.target === modal) closePass();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && modal.classList.contains("open")) {
        closePass();
      }
    });
  }

  function renderQrInto(container, payload) {
    if (!container) return;
    container.innerHTML = "";
    if (typeof window.qrcode === "function") {
      try {
        var qr = window.qrcode(0, "M");
        qr.addData(payload);
        qr.make();
        container.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 2 });
        return;
      } catch (e) {}
    }
    // Deterministic crisp geometric SVG fallback when offline
    var size = 132;
    var cells = 11;
    var step = size / cells;
    var hash = 2166136261;
    for (var i = 0; i < payload.length; i++) {
      hash ^= payload.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    var rects = [];
    for (var y = 0; y < cells; y++) {
      for (var x = 0; x < cells; x++) {
        var inFinder =
          (x < 3 && y < 3) ||
          (x >= cells - 3 && y < 3) ||
          (x < 3 && y >= cells - 3);
        var bit = ((hash >>> ((x * 3 + y * 5) % 24)) ^ (x * y)) & 1;
        if (inFinder || bit) {
          rects.push(
            '<rect x="' +
              x * step +
              '" y="' +
              y * step +
              '" width="' +
              step +
              '" height="' +
              step +
              '" fill="#110D20"/>'
          );
        }
      }
    }
    container.innerHTML =
      '<svg width="132" height="132" viewBox="0 0 132 132" aria-label="Verification code matrix">' +
      rects.join("") +
      "</svg>";
  }

  function initRevealAnimations() {
    var nodes = document.querySelectorAll("[data-reveal]");
    if (!nodes.length) return;
    if (prefersReducedMotion || typeof IntersectionObserver === "undefined") {
      nodes.forEach(function (el) {
        el.classList.add("is-revealed");
      });
      return;
    }

    // Apply subtle automatic stagger for sibling grid children lacking explicit delays
    document
      .querySelectorAll(".stats-grid, .category-grid, .bento-grid, .events-grid")
      .forEach(function (container) {
        var idx = 0;
        container.querySelectorAll(":scope > [data-reveal]").forEach(function (child) {
          if (!child.hasAttribute("data-reveal-delay")) {
            child.setAttribute("data-reveal-delay", String(Math.min(idx * 65, 320)));
          }
          idx++;
        });
      });

    var obs = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            var delay = entry.target.getAttribute("data-reveal-delay");
            if (delay) {
              entry.target.style.setProperty("--reveal-delay", delay + "ms");
            }
            entry.target.classList.add("is-revealed");
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.06, rootMargin: "0px 0px -16px 0px" }
    );

    nodes.forEach(function (el) {
      obs.observe(el);
    });
  }

  function initScrollProgress() {
    var bar = document.getElementById("scrollProgressBar");
    if (!bar || prefersReducedMotion) return;
    var ticking = false;
    function updateBar() {
      var doc = document.documentElement;
      var maxScroll = Math.max(0, doc.scrollHeight - window.innerHeight);
      var ratio = maxScroll > 0 ? Math.min(1, Math.max(0, (window.scrollY || 0) / maxScroll)) : 0;
      bar.style.setProperty("--scroll-progress", ratio.toFixed(4));
      ticking = false;
    }
    window.addEventListener(
      "scroll",
      function () {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(updateBar);
      },
      { passive: true }
    );
    updateBar();
  }

  function initCardSpotlights() {
    if (
      prefersReducedMotion ||
      (window.matchMedia && window.matchMedia("(pointer: coarse)").matches)
    ) {
      return;
    }
    document
      .querySelectorAll(".stat-card, .bento-card, .event-card, .auth-portal-card")
      .forEach(function (card) {
        card.addEventListener("mousemove", function (e) {
          var rect = card.getBoundingClientRect();
          if (!rect.width || !rect.height) return;
          card.style.setProperty("--mx", (e.clientX - rect.left).toFixed(1) + "px");
          card.style.setProperty("--my", (e.clientY - rect.top).toFixed(1) + "px");
        });
      });
  }

  function initButtonRipples() {
    if (prefersReducedMotion) return;
    document.addEventListener("pointerdown", function (e) {
      if (e.button && e.button !== 0) return;
      var target = e.target.closest(".btn, .portal-switch-tab, .hero-portal-pill");
      if (!target || target.disabled) return;
      var rect = target.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      var wave = document.createElement("span");
      wave.className = "ripple-wave";
      wave.style.left = (e.clientX - rect.left).toFixed(1) + "px";
      wave.style.top = (e.clientY - rect.top).toFixed(1) + "px";
      target.appendChild(wave);
      window.setTimeout(function () {
        wave.remove();
      }, 650);
    });
  }

  function initLoginPortalEffects() {
    var radios = document.querySelectorAll('.auth-portal-card input[type="radio"][name="role"]');
    if (!radios.length) return;
    var showcase = document.querySelector(".auth-showcase");
    var badge = document.querySelector("[data-portal-badge]");
    var titleEl = document.querySelector("[data-portal-title]");
    var copyEl = document.querySelector("[data-portal-copy]");
    var submitBtn = document.querySelector('.auth-portal-card button[type="submit"]');

    radios.forEach(function (radio) {
      radio.addEventListener("change", function () {
        if (!radio.checked) return;
        var isStudent = radio.value === "student";
        if (showcase) {
          showcase.classList.toggle("auth-showcase-student", isStudent);
          showcase.classList.toggle("auth-showcase-teacher", !isStudent);
        }
        if (badge) {
          badge.classList.toggle("portal-chip-student", isStudent);
          badge.classList.toggle("portal-chip-teacher", !isStudent);
          var span = badge.querySelector("span:last-child");
          if (span) {
            span.textContent = isStudent ? "Student Portal" : "Teacher & Organizer Portal";
          }
        }
        if (titleEl) {
          titleEl.textContent = isStudent
            ? "Your Campus Events & Pass Wallet"
            : "Faculty & Coordinator Command Center";
        }
        if (copyEl) {
          copyEl.textContent = isStudent
            ? "Discover live symposiums, cultural fests, and workshops, reserve your seat atomically, view your QR pass, and download verified A4 certificates."
            : "Create campus events, manage student accounts, track real-time registration capacity, verify attendance rosters, and export sanitized CSV reports.";
        }
        if (submitBtn) {
          submitBtn.textContent = isStudent
            ? "Login to Student Portal"
            : "Login to Teacher Portal";
        }
      });
    });
  }

  function initCounters() {
    var counters = document.querySelectorAll("[data-count-to]");
    if (!counters.length) return;

    function runCounter(el) {
      var target = parseFloat(el.getAttribute("data-count-to") || "0");
      var suffix = el.getAttribute("data-count-suffix") || "";
      if (isNaN(target)) return;
      if (prefersReducedMotion || target === 0) {
        el.textContent = Math.round(target).toLocaleString() + suffix;
        return;
      }
      var startTime = null;
      var duration = 850;
      function frame(ts) {
        if (!startTime) startTime = ts;
        var progress = Math.min(1, (ts - startTime) / duration);
        var eased = 1 - Math.pow(1 - progress, 3);
        var val = Math.round(target * eased);
        el.textContent = val.toLocaleString() + suffix;
        if (progress < 1) {
          window.requestAnimationFrame(frame);
        } else {
          el.textContent = Math.round(target).toLocaleString() + suffix;
        }
      }
      window.requestAnimationFrame(frame);
    }

    if (typeof IntersectionObserver === "undefined") {
      counters.forEach(runCounter);
      return;
    }

    var obs = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            runCounter(entry.target);
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.2 }
    );
    counters.forEach(function (c) {
      obs.observe(c);
    });
  }

  function initCardTilt() {
    if (
      prefersReducedMotion ||
      (window.matchMedia && window.matchMedia("(pointer: coarse)").matches)
    ) {
      return;
    }
    document.querySelectorAll("[data-tilt]").forEach(function (card) {
      card.addEventListener("mousemove", function (e) {
        var rect = card.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        var x = (e.clientX - rect.left) / rect.width - 0.5;
        var y = (e.clientY - rect.top) / rect.height - 0.5;
        card.style.transform =
          "perspective(900px) rotateX(" +
          (-y * 5.5).toFixed(2) +
          "deg) rotateY(" +
          (x * 5.5).toFixed(2) +
          "deg) translateY(-4px)";
      });
      card.addEventListener("mouseleave", function () {
        card.style.transform = "";
      });
    });
  }

  function initParallaxOrbs() {
    if (prefersReducedMotion) return;
    var orbs = document.querySelectorAll("[data-parallax]");
    if (!orbs.length) return;
    var ticking = false;
    window.addEventListener(
      "scroll",
      function () {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(function () {
          var sy = window.scrollY || 0;
          orbs.forEach(function (orb) {
            var factor = parseFloat(orb.getAttribute("data-parallax") || "0.08");
            orb.style.transform = "translate3d(0, " + (sy * factor).toFixed(1) + "px, 0)";
          });
          ticking = false;
        });
      },
      { passive: true }
    );
  }

  function initViewToggle() {
    var grid = document.getElementById("eventsCollectionGrid");
    var btns = document.querySelectorAll("[data-view-mode]");
    if (!grid || !btns.length) return;

    function applyMode(mode) {
      var isList = mode === "list";
      grid.classList.toggle("list-view", isList);
      btns.forEach(function (b) {
        var active = b.getAttribute("data-view-mode") === mode;
        b.classList.toggle("btn-primary", active);
        b.classList.toggle("btn-secondary", !active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }

    try {
      var saved = window.localStorage.getItem("eventraViewMode");
      if (saved === "list" || saved === "grid") applyMode(saved);
    } catch (e) {}

    btns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var mode = btn.getAttribute("data-view-mode") || "grid";
        applyMode(mode);
        try {
          window.localStorage.setItem("eventraViewMode", mode);
        } catch (e) {}
      });
    });
  }

  function initAttendanceHelpers() {
    document.querySelectorAll("[data-mark-all]").forEach(function (button) {
      button.addEventListener("click", function () {
        var targetStatus = button.getAttribute("data-mark-all");
        document
          .querySelectorAll('input[type="radio"][data-attendance-radio]')
          .forEach(function (radio) {
            if (radio.value === targetStatus) radio.checked = true;
          });
      });
    });
  }

  function initPageLoader() {
    var preloader = document.getElementById("appPreloader");
    var bar = document.getElementById("routeLoaderBar");
    var pill = document.getElementById("eventraLoaderPill");
    var pillText = document.getElementById("eventraLoaderText");
    var safetyTimer = null;
    var enterTimer = null;

    function hidePreloader() {
      if (preloader) {
        preloader.classList.add("is-hidden");
        preloader.setAttribute("aria-hidden", "true");
      }
    }

    function startLoader(label) {
      if (enterTimer) {
        window.clearTimeout(enterTimer);
        enterTimer = null;
      }
      if (pillText && label) {
        pillText.textContent = label;
      }
      if (bar) {
        bar.classList.remove("is-entering");
        bar.classList.add("is-loading");
      }
      if (pill) {
        pill.classList.add("is-visible");
        pill.setAttribute("aria-hidden", "false");
      }
      if (safetyTimer) window.clearTimeout(safetyTimer);
      safetyTimer = window.setTimeout(stopLoader, 9000);
    }

    function stopLoader() {
      if (safetyTimer) {
        window.clearTimeout(safetyTimer);
        safetyTimer = null;
      }
      if (enterTimer) {
        window.clearTimeout(enterTimer);
        enterTimer = null;
      }
      hidePreloader();
      if (bar) {
        bar.classList.remove("is-loading");
        bar.classList.remove("is-entering");
      }
      if (pill) {
        pill.classList.remove("is-visible");
        pill.setAttribute("aria-hidden", "true");
      }
    }

    window.__eventraStartLoader = startLoader;
    window.__eventraStopLoader = stopLoader;

    if (prefersReducedMotion) {
      stopLoader();
    } else {
      // Hold branded preloader briefly (~880ms) so the progress & orbital animation complete cleanly
      enterTimer = window.setTimeout(stopLoader, 880);
      // Failsafe cleanup even if timers pause momentarily
      window.setTimeout(hidePreloader, 2600);
    }

    document.addEventListener("click", function (e) {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        return;
      }
      var link = e.target.closest("a[href]");
      if (!link) return;
      var href = link.getAttribute("href") || "";
      if (
        !href ||
        href.charAt(0) === "#" ||
        link.hasAttribute("download") ||
        link.getAttribute("target") === "_blank" ||
        href.indexOf("mailto:") === 0 ||
        href.indexOf("tel:") === 0 ||
        href.indexOf("javascript:") === 0 ||
        href.indexOf("/export") !== -1
      ) {
        return;
      }
      if (link.origin && link.origin !== window.location.origin) {
        return;
      }
      startLoader("Loading page...");
    });

    window.addEventListener("pageshow", function (event) {
      if (event && event.persisted) {
        stopLoader();
      }
    });
  }

  function initPasswordHelpers() {
    var passwordInput = document.getElementById("password");
    var confirmInput = document.getElementById("confirm_password");
    var matchHint = document.getElementById("passwordMatchHint");

    if (passwordInput && confirmInput && matchHint) {
      var updateMatchHint = function () {
        if (!confirmInput.value) {
          matchHint.textContent = "";
          return;
        }
        if (passwordInput.value === confirmInput.value) {
          matchHint.textContent = "Passwords match.";
          matchHint.style.color = "#4ADE80";
        } else {
          matchHint.textContent = "Passwords do not match.";
          matchHint.style.color = "#FCA5A5";
        }
      };
      passwordInput.addEventListener("input", updateMatchHint);
      confirmInput.addEventListener("input", updateMatchHint);
    }

    document.addEventListener("click", function (event) {
      var toggleBtn = event.target.closest("[data-password-toggle]");
      if (!toggleBtn) return;
      var targetId = toggleBtn.getAttribute("data-password-toggle");
      var input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      var reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      toggleBtn.setAttribute("aria-pressed", reveal ? "true" : "false");
      toggleBtn.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
      toggleBtn.textContent = reveal ? "Hide" : "Show";
    });

    document.addEventListener("submit", function (event) {
      var form = event.target;
      if (!form || !form.matches || event.defaultPrevented) {
        return;
      }
      var action = (form.getAttribute("action") || "").toLowerCase();
      if (action.indexOf("/export") !== -1) {
        return;
      }
      var isGuarded = form.matches("form[data-prevent-double-submit]");
      if (isGuarded && form.dataset.submitting === "true") {
        event.preventDefault();
        return;
      }
      var loadingLabel = action.indexOf("login") !== -1
        ? "Signing in..."
        : action.indexOf("setup") !== -1
          ? "Creating account..."
          : action.indexOf("logout") !== -1
            ? "Signing out..."
            : "Processing...";

      if (typeof window.__eventraStartLoader === "function") {
        window.__eventraStartLoader(loadingLabel);
      }

      if (isGuarded) {
        form.dataset.submitting = "true";
        var submitBtn = form.querySelector('button[type="submit"]');
        if (submitBtn) {
          submitBtn.dataset.originalHtml = submitBtn.innerHTML;
          submitBtn.classList.add("is-loading");
          submitBtn.setAttribute("aria-busy", "true");
          submitBtn.innerHTML =
            '<span class="btn-spinner" aria-hidden="true"></span><span>' +
            loadingLabel +
            "</span>";
        }
      }
    });

    window.addEventListener("pageshow", function () {
      document
        .querySelectorAll("form[data-prevent-double-submit]")
        .forEach(function (form) {
          delete form.dataset.submitting;
          var submitBtn = form.querySelector('button[type="submit"]');
          if (submitBtn && submitBtn.dataset.originalHtml) {
            submitBtn.innerHTML = submitBtn.dataset.originalHtml;
            submitBtn.classList.remove("is-loading");
            submitBtn.removeAttribute("aria-busy");
          }
        });
    });
  }

  function initSwipers() {
    if (typeof window.Swiper !== "function") return;

    document.querySelectorAll("[data-swiper='hero']").forEach(function (el) {
      var nextBtn = el.querySelector("[data-swiper-next]");
      var prevBtn = el.querySelector("[data-swiper-prev]");
      var pag = el.querySelector(".swiper-pagination");
      var playBtn = el.querySelector("[data-autoplay-toggle]");

      var instance = new window.Swiper(el, {
        loop: el.querySelectorAll(".swiper-slide").length > 1,
        speed: 620,
        grabCursor: true,
        keyboard: { enabled: true },
        autoplay: prefersReducedMotion
          ? false
          : { delay: 4200, disableOnInteraction: false },
        pagination: pag ? { el: pag, clickable: true } : false,
        navigation:
          nextBtn && prevBtn ? { nextEl: nextBtn, prevEl: prevBtn } : false,
      });

      if (playBtn && instance.autoplay) {
        playBtn.addEventListener("click", function () {
          var paused = playBtn.getAttribute("data-paused") === "true";
          if (paused) {
            instance.autoplay.start();
            playBtn.setAttribute("data-paused", "false");
            playBtn.setAttribute("aria-label", "Pause featured carousel");
            playBtn.textContent = "Pause";
          } else {
            instance.autoplay.stop();
            playBtn.setAttribute("data-paused", "true");
            playBtn.setAttribute("aria-label", "Play featured carousel");
            playBtn.textContent = "Play";
          }
        });
      }
    });

    document.querySelectorAll("[data-swiper='carousel']").forEach(function (el) {
      var wrap = el.closest("[data-carousel-wrap]") || el.parentElement;
      var nextBtn = wrap ? wrap.querySelector("[data-carousel-next]") : null;
      var prevBtn = wrap ? wrap.querySelector("[data-carousel-prev]") : null;
      var pag = el.querySelector(".swiper-pagination");
      var slideCount = el.querySelectorAll(".swiper-slide").length;

      new window.Swiper(el, {
        slidesPerView: slideCount <= 1 ? 1 : 1.08,
        spaceBetween: 16,
        grabCursor: true,
        keyboard: { enabled: true },
        pagination: pag ? { el: pag, clickable: true } : false,
        navigation:
          nextBtn && prevBtn ? { nextEl: nextBtn, prevEl: prevBtn } : false,
        breakpoints: {
          640: { slidesPerView: Math.min(slideCount || 1, 2), spaceBetween: 18 },
          1040: { slidesPerView: Math.min(slideCount || 1, 3), spaceBetween: 20 },
        },
      });
    });

    document.querySelectorAll("[data-swiper='gallery']").forEach(function (el) {
      var nextBtn = el.querySelector("[data-gallery-next]");
      var prevBtn = el.querySelector("[data-gallery-prev]");
      var pag = el.querySelector(".swiper-pagination");
      new window.Swiper(el, {
        loop: el.querySelectorAll(".swiper-slide").length > 1,
        speed: 500,
        grabCursor: true,
        keyboard: { enabled: true },
        pagination: pag ? { el: pag, clickable: true } : false,
        navigation:
          nextBtn && prevBtn ? { nextEl: nextBtn, prevEl: prevBtn } : false,
      });
    });
  }

  function initCharts() {
    if (typeof window.Chart === "undefined") return;
    window.Chart.defaults.color = "#A9A1BA";
    window.Chart.defaults.borderColor = "rgba(177, 138, 255, 0.14)";
    window.Chart.defaults.font.family = "'Inter', sans-serif";

    document
      .querySelectorAll("script[data-chart-for]")
      .forEach(function (dataScript) {
        var canvasId = dataScript.getAttribute("data-chart-for");
        var canvas = canvasId ? document.getElementById(canvasId) : null;
        if (!canvas) return;
        var cfg;
        try {
          cfg = JSON.parse(dataScript.textContent || "{}");
        } catch (e) {
          return;
        }
        if (!cfg || !cfg.type || !cfg.data) return;
        new window.Chart(canvas.getContext("2d"), {
          type: cfg.type,
          data: cfg.data,
          options: Object.assign(
            {
              responsive: true,
              maintainAspectRatio: false,
              animation: prefersReducedMotion ? false : { duration: 750 },
              plugins: {
                legend: {
                  labels: { color: "#FFFFFF", usePointStyle: true, padding: 16 },
                },
              },
            },
            cfg.options || {}
          ),
        });
      });
  }

  function initBookingConfetti() {
    var flag = document.querySelector("[data-celebrate-booking]");
    if (!flag || prefersReducedMotion) return;

    var canvas = document.createElement("canvas");
    canvas.style.position = "fixed";
    canvas.style.inset = "0";
    canvas.style.width = "100vw";
    canvas.style.height = "100vh";
    canvas.style.pointerEvents = "none";
    canvas.style.zIndex = "999";
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
    document.body.appendChild(canvas);

    var ctx = canvas.getContext("2d");
    var colors = ["#9257FF", "#B18AFF", "#6935D5", "#FFFFFF", "#38BDF8", "#22C55E"];
    var particles = [];
    for (var i = 0; i < 85; i++) {
      particles.push({
        x: canvas.width * (0.2 + Math.random() * 0.6),
        y: canvas.height * 0.25,
        vx: (Math.random() - 0.5) * 11,
        vy: -Math.random() * 10 - 3,
        size: 5 + Math.random() * 6,
        color: colors[i % colors.length],
        rot: Math.random() * Math.PI * 2,
        vr: (Math.random() - 0.5) * 0.24,
        alpha: 1,
      });
    }

    var ticks = 0;
    function tick() {
      ticks++;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      var alive = false;
      for (var i = 0; i < particles.length; i++) {
        var p = particles[i];
        p.x += p.vx;
        p.y += p.vy;
        p.vy += 0.28;
        p.rot += p.vr;
        p.alpha = Math.max(0, p.alpha - 0.012);
        if (p.alpha > 0 && p.y < canvas.height + 20) {
          alive = true;
          ctx.save();
          ctx.globalAlpha = p.alpha;
          ctx.translate(p.x, p.y);
          ctx.rotate(p.rot);
          ctx.fillStyle = p.color;
          ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size * 0.6);
          ctx.restore();
        }
      }
      if (alive && ticks < 140) {
        window.requestAnimationFrame(tick);
      } else {
        canvas.remove();
      }
    }
    window.requestAnimationFrame(tick);
  }

  function initEventCoverEditor() {
    var editor = document.getElementById("eventCoverEditor");
    if (!editor) return;

    var fileInput = document.getElementById("cover_file");
    var urlInput = document.getElementById("cover_url");
    var dropzone = document.getElementById("coverDropzone");
    var statusEl = document.getElementById("coverFileStatus");
    var removeWrap = document.getElementById("removeCoverWrap");
    var removeCheck = document.getElementById("remove_cover");
    var clearBtn = document.getElementById("clearSelectedCoverBtn");
    var previewImg = document.getElementById("eventCoverPreviewImg");

    var titleInput = document.getElementById("title");
    var catInput = document.getElementById("category");
    var venueInput = document.getElementById("venue");
    var dateInput = document.getElementById("event_date");
    var timeInput = document.getElementById("start_time");
    var seatsInput = document.getElementById("max_participants");

    var previewTitle = document.getElementById("previewTitleText");
    var previewCat = document.getElementById("previewCategoryBadge");
    var previewVenue = document.getElementById("previewVenueText");
    var previewSchedule = document.getElementById("previewScheduleText");
    var previewSeats = document.getElementById("previewSeatsBadge");

    var categoryCovers = {};
    try {
      categoryCovers = JSON.parse(editor.getAttribute("data-category-covers") || "{}");
    } catch (e) {}

    var initialCover = editor.getAttribute("data-initial-cover") || "";
    var activeObjectUrl = null;

    function revokeTempUrl() {
      if (activeObjectUrl) {
        try {
          URL.revokeObjectURL(activeObjectUrl);
        } catch (e) {}
        activeObjectUrl = null;
      }
    }

    function fallbackCategoryCover() {
      var cat = catInput ? catInput.value : "Other";
      return categoryCovers[cat] || initialCover || "";
    }

    function refreshMetaPreview() {
      if (previewTitle && titleInput) {
        previewTitle.textContent = titleInput.value.trim() || "Your Event Title Preview";
      }
      if (previewCat && catInput) {
        previewCat.textContent = catInput.value || "Event";
      }
      if (previewVenue && venueInput) {
        previewVenue.textContent = venueInput.value.trim() || "Campus Auditorium";
      }
      if (previewSchedule && dateInput && timeInput) {
        previewSchedule.textContent =
          (dateInput.value || "YYYY-MM-DD") + " \u00b7 " + (timeInput.value || "10:00");
      }
      if (previewSeats && seatsInput) {
        var seats = parseInt(seatsInput.value || "50", 10);
        previewSeats.textContent = (isNaN(seats) || seats < 1 ? 50 : seats) + " Seats Left";
      }
    }

    function refreshPreviewImage() {
      if (!previewImg) return;
      if (removeCheck && removeCheck.checked) {
        previewImg.src = fallbackCategoryCover();
        return;
      }
      if (activeObjectUrl) {
        previewImg.src = activeObjectUrl;
        return;
      }
      var typedUrl = urlInput ? urlInput.value.trim() : "";
      if (typedUrl && /^https?:\/\/\S+$/i.test(typedUrl)) {
        previewImg.src = typedUrl;
        return;
      }
      var catUrl = fallbackCategoryCover();
      if (initialCover && initialCover.indexOf("/events/") !== -1) {
        previewImg.src = initialCover;
      } else {
        previewImg.src = catUrl || initialCover;
      }
    }

    function formatKb(bytes) {
      if (bytes >= 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(2) + " MB";
      return Math.max(1, Math.round(bytes / 1024)) + " KB";
    }

    function optimizeImageFileIfNeeded(file) {
      return new Promise(function (resolve) {
        var compressible =
          file &&
          file.size > 480 * 1024 &&
          /^image\/(jpeg|png|webp)$/i.test(file.type || "");
        if (!compressible || typeof DataTransfer === "undefined") {
          resolve(file);
          return;
        }
        var tempUrl = URL.createObjectURL(file);
        var img = new Image();
        img.onload = function () {
          try {
            var maxW = 1400;
            var scale = img.width > maxW ? maxW / img.width : 1;
            var canvas = document.createElement("canvas");
            canvas.width = Math.max(1, Math.round(img.width * scale));
            canvas.height = Math.max(1, Math.round(img.height * scale));
            var ctx = canvas.getContext("2d");
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            var targetMime = file.type === "image/png" ? "image/png" : "image/webp";
            canvas.toBlob(
              function (blob) {
                URL.revokeObjectURL(tempUrl);
                if (blob && blob.size < file.size && blob.size <= 2 * 1024 * 1024) {
                  var ext = targetMime === "image/png" ? ".png" : ".webp";
                  var base = file.name.replace(/\.[^.]+$/, "");
                  resolve(new File([blob], base + ext, { type: targetMime }));
                } else {
                  resolve(file);
                }
              },
              targetMime,
              0.86
            );
          } catch (e) {
            URL.revokeObjectURL(tempUrl);
            resolve(file);
          }
        };
        img.onerror = function () {
          URL.revokeObjectURL(tempUrl);
          resolve(file);
        };
        img.src = tempUrl;
      });
    }

    function handleChosenFile(rawFile) {
      if (!rawFile || !fileInput) return;
      if (!/^image\/(png|jpeg|webp|gif)$/i.test(rawFile.type || "")) {
        if (statusEl) {
          statusEl.textContent = "Please choose a valid PNG, JPG, WebP, or GIF image.";
          statusEl.style.color = "#FCA5A5";
        }
        fileInput.value = "";
        return;
      }

      if (removeCheck) removeCheck.checked = false;
      if (statusEl) {
        statusEl.textContent = "Preparing cover preview...";
        statusEl.style.color = "var(--text-secondary)";
      }

      optimizeImageFileIfNeeded(rawFile).then(function (finalFile) {
        if (finalFile.size > 2 * 1024 * 1024) {
          if (statusEl) {
            statusEl.textContent =
              "Image is " + formatKb(finalFile.size) + " (max 2 MB allowed).";
            statusEl.style.color = "#FCA5A5";
          }
          fileInput.value = "";
          return;
        }
        if (finalFile !== rawFile && typeof DataTransfer !== "undefined") {
          try {
            var dt = new DataTransfer();
            dt.items.add(finalFile);
            fileInput.files = dt.files;
          } catch (e) {}
        }
        revokeTempUrl();
        activeObjectUrl = URL.createObjectURL(finalFile);
        if (clearBtn) clearBtn.hidden = false;
        if (statusEl) {
          var note = finalFile !== rawFile
            ? "Selected " + finalFile.name + " (optimized from " + formatKb(rawFile.size) + " to " + formatKb(finalFile.size) + ")"
            : "Selected " + finalFile.name + " (" + formatKb(finalFile.size) + ")";
          statusEl.textContent = note;
          statusEl.style.color = "#4ADE80";
        }
        refreshPreviewImage();
      });
    }

    if (fileInput) {
      fileInput.addEventListener("change", function () {
        var f = fileInput.files && fileInput.files[0];
        if (f) handleChosenFile(f);
      });
    }

    if (dropzone && fileInput) {
      ["dragenter", "dragover"].forEach(function (evName) {
        dropzone.addEventListener(evName, function (e) {
          e.preventDefault();
          dropzone.classList.add("is-dragover");
        });
      });
      ["dragleave", "drop"].forEach(function (evName) {
        dropzone.addEventListener(evName, function (e) {
          e.preventDefault();
          dropzone.classList.remove("is-dragover");
        });
      });
      dropzone.addEventListener("drop", function (e) {
        var files = e.dataTransfer && e.dataTransfer.files;
        if (files && files[0]) {
          try {
            var dt = new DataTransfer();
            dt.items.add(files[0]);
            fileInput.files = dt.files;
          } catch (err) {}
          handleChosenFile(files[0]);
        }
      });
    }

    if (clearBtn && fileInput) {
      clearBtn.addEventListener("click", function () {
        fileInput.value = "";
        revokeTempUrl();
        clearBtn.hidden = true;
        if (statusEl) statusEl.textContent = "";
        refreshPreviewImage();
      });
    }

    if (urlInput) {
      urlInput.addEventListener("input", function () {
        if (removeCheck && urlInput.value.trim()) removeCheck.checked = false;
        refreshPreviewImage();
      });
    }

    if (removeCheck) {
      removeCheck.addEventListener("change", function () {
        if (removeCheck.checked) {
          if (fileInput) fileInput.value = "";
          if (urlInput) urlInput.value = "";
          revokeTempUrl();
          if (clearBtn) clearBtn.hidden = true;
          if (statusEl) {
            statusEl.textContent = "Custom cover will reset to the category graphic upon save.";
            statusEl.style.color = "var(--text-secondary)";
          }
        }
        refreshPreviewImage();
      });
    }

    if (previewImg) {
      previewImg.addEventListener("error", function () {
        var fb = fallbackCategoryCover();
        if (fb && previewImg.getAttribute("src") !== fb) {
          previewImg.src = fb;
          if (statusEl && urlInput && urlInput.value.trim()) {
            statusEl.textContent = "URL preview could not load — check the image link.";
            statusEl.style.color = "#FCD34D";
          }
        }
      });
    }

    [titleInput, venueInput, dateInput, timeInput, seatsInput].forEach(function (el) {
      if (el) el.addEventListener("input", refreshMetaPreview);
    });
    if (catInput) {
      catInput.addEventListener("change", function () {
        refreshMetaPreview();
        refreshPreviewImage();
      });
    }

    if (removeWrap && removeWrap.hidden === false && statusEl && !statusEl.textContent) {
      statusEl.textContent = "Showing currently saved cover image.";
    }
    refreshMetaPreview();
  }
})();
