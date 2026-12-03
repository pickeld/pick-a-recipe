package com.pickel.pickarecipe.nav.feel

/** What tapping the bottom tab that is already selected does. */
enum class ReselectStep {
    /** Screens are pushed on the tab: back to its root, through the stack's own pop (its animators follow the system animation scale). */
    POP_TO_ROOT,

    /** At the root: its page scrolls to the top. */
    SCROLL_TOP,

    /** At the root with a web sheet or dialog open: the page under it stays put. */
    NONE,
}

fun reselectStep(depth: Int, overlayOpen: Boolean): ReselectStep = when {
    depth > 0 -> ReselectStep.POP_TO_ROOT
    overlayOpen -> ReselectStep.NONE
    else -> ReselectStep.SCROLL_TOP
}

/**
 * Scrolls the page to the top. In app mode the document scrolls (app-shell.tsx), so that is
 * `document.scrollingElement`; a `[data-scroll-root]` or `main` that scrolls by itself is
 * scrolled too, in case a page keeps its own container. Smooth unless [animate] is off (the
 * system's animations are) or the page prefers reduced motion. No bridge event: plain script.
 */
fun scrollTopScript(animate: Boolean): String = """
    (function (animate) {
      var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      var behavior = animate && !reduce ? 'smooth' : 'auto';
      var seen = [];
      function top(el) {
        if (!el || seen.indexOf(el) >= 0) return;
        seen.push(el);
        if (el.scrollTop > 0) el.scrollTo({ top: 0, behavior: behavior });
      }
      top(document.scrollingElement || document.documentElement);
      document.querySelectorAll('[data-scroll-root], main').forEach(top);
    })($animate);
""".trimIndent()
