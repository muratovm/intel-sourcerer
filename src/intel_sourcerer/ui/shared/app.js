"use strict";
// Loaded before first paint on every page, so the theme never flashes.
(() => {
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const stored = () => {
    try {
      const value = localStorage.getItem("intel-theme");
      if (value === "light" || value === "dark") return value;
    } catch {}
    return dark.matches ? "dark" : "light";
  };
  const LABELS = { light: "☀ Light", dark: "☾ Dark" };
  function syncButtons() {
    const choice = stored();
    document.querySelectorAll("[data-theme-cycle]").forEach((btn) => {
      btn.textContent = LABELS[choice] || LABELS.light;
      btn.setAttribute("aria-label", `Color theme: ${choice}. Click to switch to ${choice === "dark" ? "light" : "dark"}.`);
    });
    const select = document.getElementById("theme-select");
    if (select && select.value !== choice) select.value = choice;
  }
  function apply() {
    const choice = stored();
    document.documentElement.dataset.theme = choice;
    syncButtons();
  }
  apply();
  // Library full screen hides everything above the split view; set before paint so the header never flashes.
  try {
    if (location.pathname === "/library" && localStorage.getItem("intel-library-full") === "1" && matchMedia("(min-width: 860px)").matches)
      document.documentElement.dataset.libraryFull = "";
  } catch {}
  // The wide-screen sidebar remembers being collapsed; set before paint so it never jumps.
  const SIDEBAR_KEY = "intel-sidebar";
  try {
    if (localStorage.getItem(SIDEBAR_KEY) === "collapsed") document.documentElement.dataset.sidebar = "collapsed";
  } catch {}
  function syncSidebarButtons() {
    const collapsed = document.documentElement.dataset.sidebar === "collapsed";
    document.querySelectorAll("[data-sidebar-toggle]").forEach((btn) => {
      btn.textContent = collapsed ? "»" : "«";
      btn.setAttribute("aria-expanded", String(!collapsed));
      btn.setAttribute("aria-label", collapsed ? "Expand sidebar" : "Collapse sidebar");
      btn.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
    });
  }
  function setSidebar(collapsed) {
    if (collapsed) document.documentElement.dataset.sidebar = "collapsed";
    else delete document.documentElement.dataset.sidebar;
    try {
      if (collapsed) localStorage.setItem(SIDEBAR_KEY, "collapsed");
      else localStorage.removeItem(SIDEBAR_KEY);
    } catch {}
    syncSidebarButtons();
  }
  document.addEventListener("click", (event) => {
    if (event.target.closest("[data-sidebar-toggle]")) setSidebar(document.documentElement.dataset.sidebar !== "collapsed");
  });
  document.addEventListener("DOMContentLoaded", () => {
    syncSidebarButtons();
    // On phones the page links scroll sideways; keep the current page's link in view.
    // Stats and Account are added after the server marks the current page, so mark them here.
    if (!document.querySelector(".builder-links .active")) {
      const here = [...document.querySelectorAll(".builder-links a")].find((link) => link.pathname === location.pathname);
      if (here) {
        here.classList.add("active");
        here.setAttribute("aria-current", "page");
      }
    }
    const active = document.querySelector(".builder-links .active");
    const row = active?.parentElement;
    if (row && row.scrollWidth > row.clientWidth) row.scrollLeft = Math.max(0, active.offsetLeft - row.clientWidth / 2);
  });
  dark.addEventListener("change", apply);
  window.addEventListener("storage", (event) => {
    if (event.key === "intel-theme") apply();
    if (event.key === SIDEBAR_KEY) {
      if (event.newValue === "collapsed") document.documentElement.dataset.sidebar = "collapsed";
      else delete document.documentElement.dataset.sidebar;
      syncSidebarButtons();
    }
  });
  document.addEventListener("DOMContentLoaded", () => {
    syncButtons();
    document.querySelectorAll("[data-theme-cycle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = stored() === "dark" ? "light" : "dark";
        window.intelTheme.set(next, btn);
      });
    });
  });
  window.intelTheme = {
    get: stored,
    set(choice, originEl = null) {
      const nextScheme = choice === "dark" ? "dark" : "light";
      const prevScheme = document.documentElement.dataset.theme;
      const commit = () => {
        try {
          if (nextScheme === (dark.matches ? "dark" : "light")) {
            localStorage.removeItem("intel-theme");
          } else {
            localStorage.setItem("intel-theme", nextScheme);
          }
        } catch {}
        apply();
      };
      if (originEl && prevScheme !== nextScheme && window.intelMagic?.eclipseTheme) {
        window.intelMagic.eclipseTheme(originEl, commit);
      } else {
        commit();
      }
    },
  };
  // Guest sessions promise nothing is kept, so they stay out of the offline cache.
  if ("serviceWorker" in navigator && !/^\/(guest|temporary)/.test(location.pathname))
    navigator.serviceWorker.register("/sw.js").catch(() => {});
})();
