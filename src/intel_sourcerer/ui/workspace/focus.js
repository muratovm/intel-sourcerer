// Server timestamps preserve elapsed time across refreshes. Only running time counts.
(() => {
  const element = (id) => document.getElementById(id);
  let article = null,
    session = null,
    receivedAt = 0,
    busy = false;
  const terminal = () =>
    !session || ["completed", "abandoned"].includes(session.status);
  function elapsed() {
    return (
      (session?.elapsed_seconds || 0) +
      (session?.status === "running"
        ? (performance.now() - receivedAt) / 1000
        : 0)
    );
  }
  function clock(seconds) {
    const value = Math.ceil(Math.abs(seconds));
    return `${Math.floor(value / 60)
      .toString()
      .padStart(2, "0")}:${(value % 60).toString().padStart(2, "0")}`;
  }
  function render() {
    if (!article) return;
    const active = !terminal(),
      same = active && session.article_url === article.url;
    const timed = !["audio", "video"].includes(article.content_format);
    element("focus-minutes").disabled = busy || active;
    element("focus-target").hidden = active || !timed;
    element("focus-status").hidden = !active && timed;
    element("focus-progress").hidden = !same;
    element("focus-start").hidden = active || !timed;
    element("focus-pause").hidden = !same;
    element("focus-finish").hidden = !same;
    element("focus-end").hidden = !active;
    for (const id of [
      "focus-start",
      "focus-pause",
      "focus-finish",
      "focus-end",
    ])
      element(id).disabled = busy;
    // The reader shows its own Mark read button only while no timer runs on this article.
    document.dispatchEvent(new CustomEvent("focus-render", { detail: { timing: same } }));
    element("focus-pause").textContent =
      session?.status === "paused" ? "Resume" : "Pause";
    if (same) {
      element("focus-minutes").value = session.target_seconds / 60;
      const remaining = session.target_seconds - elapsed();
      element("focus-clock").textContent =
        (remaining < 0 ? "+" : "") + clock(remaining);
      element("focus-clock").classList.toggle("overtime", remaining < 0);
      element("focus-caption").textContent =
        session.status === "paused"
          ? "paused"
          : remaining < 0
            ? "over target"
            : `left of ${session.target_seconds / 60} min`;
      element("focus-progress").max = session.target_seconds;
      element("focus-progress").value = Math.min(
        elapsed(),
        session.target_seconds,
      );
    } else {
      element("focus-clock").textContent = active
        ? "Timer paused elsewhere"
        : "";
      element("focus-caption").textContent = active
        ? "End that attempt to time this article"
        : "Use the playback controls below";
      element("focus-clock").classList.remove("overtime");
      element("focus-progress").value = 0;
    }
  }
  function message(text) {
    element("focus-message").hidden = !text;
    element("focus-message").textContent = text;
  }
  // A pause the app made (tab hidden, article left) is remembered per tab, so coming back resumes it.
  // A pause you press yourself is not, so it stays paused.
  const AUTO_KEY = "focus-auto-paused";
  function markAutoPaused(id) {
    try {
      sessionStorage.setItem(AUTO_KEY, String(id));
    } catch {}
  }
  function takeAutoPaused(id) {
    try {
      if (sessionStorage.getItem(AUTO_KEY) !== String(id)) return false;
      sessionStorage.removeItem(AUTO_KEY);
      return true;
    } catch {
      return false;
    }
  }
  function clearAutoPaused() {
    try {
      sessionStorage.removeItem(AUTO_KEY);
    } catch {}
  }
  async function resumeIfAutoPaused() {
    if (
      !document.hidden &&
      article &&
      session?.status === "paused" &&
      session.article_url === article.url &&
      takeAutoPaused(session.id)
    )
      await request({ action: "resume", id: session.id });
  }
  async function request(data, keepalive = false) {
    const response = await fetch(
      "/api/timer",
      data
        ? {
            method: "POST",
            // Lets the pause reach the server even when the page is being left.
            keepalive,
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]')
                .content,
            },
            body: JSON.stringify(data),
          }
        : {},
    );
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to save timer.");
    session = result.session;
    receivedAt = performance.now();
    render();
  }
  async function action(name) {
    if (busy) return;
    busy = true;
    clearAutoPaused();
    render();
    try {
      if (name === "finish") await saveNow();
      await request({
        action: name,
        id: session?.id,
        url: article.url,
        target_seconds: Math.round(Number(element("focus-minutes").value) * 60),
      });
      if (name === "finish") {
        article.is_read = true;
        currentArticle.is_read = true;
        element("article-meta").textContent = readerMetadata(currentArticle);
        window.syncStandaloneReadUI?.();
        window.intelMagic?.celebrate(element("focus-status"), { tone: "emerald", intensity: 1.25 });
        const seconds = session.elapsed_seconds;
        message(
          `Session saved · ${seconds <= session.target_seconds ? "Within target" : "Over target"} · ${clock(seconds)} active · ${Math.round(session.word_count / Math.max(seconds / 60, 1 / 60))} words/min. ${document.body.classList.contains("temporary-session") ? "Timing stays in this tab; export to keep it." : "Your reading stats are updated."}`,
        );
      } else if (name === "abandon")
        message(
          "Attempt ended. It won’t count toward your completed-session pace.",
        );
    } catch (error) {
      message(error.message);
    } finally {
      busy = false;
      render();
    }
  }
  window.pauseFocusTimer = async (tabHidden = false) => {
    if (session?.status !== "running") return;
    markAutoPaused(session.id);
    await request({ action: "pause", id: session.id }, true);
    // A quick switch away and back can return before the pause has saved.
    if (tabHidden && !document.hidden) await resumeIfAutoPaused();
  };
  document.addEventListener("reader-article", async (event) => {
    article = event.detail;
    message("");
    element("focus-minutes").value = focusMinutes(article);
    try {
      await request();
      if (
        session &&
        session.article_url !== article.url &&
        session.status === "running"
      )
        await window.pauseFocusTimer();
      else await resumeIfAutoPaused();
    } catch (error) {
      message(error.message);
    }
  });
  element("focus-start").onclick = () => action("start");
  element("focus-pause").onclick = () =>
    action(session?.status === "paused" ? "resume" : "pause");
  element("focus-finish").onclick = () => action("finish");
  element("focus-end").onclick = () => action("abandon");
  // Switching tabs pauses a session, avoiding accidental background reading time; coming back resumes it.
  document.addEventListener("visibilitychange", () => {
    (document.hidden ? window.pauseFocusTimer(true) : resumeIfAutoPaused()).catch(
      (error) => message(error.message),
    );
  });
  setInterval(render, 250);
})();
