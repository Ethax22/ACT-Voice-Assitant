/*
 * Agni AI: loader for the college website.
 *
 * One line in the header of every page:
 *   <script src="https://YOUR-AI-SERVER/embed.js" async></script>
 *
 * It adds a fixed iframe in the bottom-right corner that loads the widget from the
 * AI server (index.html?embed=1). An iframe keeps the WordPress theme's CSS and
 * scripts away from the widget and the widget's away from the site; the voice,
 * chat and API keys all stay on the AI server. The iframe is just big enough for
 * the "Voice chat" button until the visitor opens the panel, then it grows.
 *
 * This file has no keys and no settings. It works out the server address from its
 * own <script src>, so moving the server means changing that one line.
 */
(function () {
  'use strict';
  if (window.__agniAiLoaded) return;

  // document.currentScript is empty if a caching plugin re-injects the tag; look for it.
  var tag = document.currentScript;
  if (!tag || !tag.src) {
    var all = document.getElementsByTagName('script');
    for (var i = all.length - 1; i >= 0; i--) {
      if (/\/embed\.js(\?|$)/.test(all[i].src || '')) { tag = all[i]; break; }
    }
  }
  if (!tag || !tag.src) return;
  window.__agniAiLoaded = true;

  var base = new URL('.', tag.src).href;          // folder the widget is served from
  var serverOrigin = new URL(tag.src).origin;

  // Pixels. Closed: room for the launcher button and its shadow. Open: the panel.
  var CLOSED_W = 240, CLOSED_H = 110, OPEN_W = 420, OPEN_H = 720;
  var isOpen = false, closeTimer = null, frame = null;

  function fit() {
    var vw = window.innerWidth, vh = window.innerHeight;
    frame.style.width = Math.min(isOpen ? OPEN_W : CLOSED_W, vw) + 'px';
    frame.style.height = Math.min(isOpen ? OPEN_H : CLOSED_H, vh) + 'px';
  }

  function build() {
    if (frame || !document.body) return;
    frame = document.createElement('iframe');
    frame.src = base + 'index.html?embed=1';
    frame.title = 'Agni AI';
    // The microphone has to be handed to the iframe explicitly, or voice calls fail.
    frame.setAttribute('allow', 'microphone; autoplay');
    frame.setAttribute('loading', 'lazy');
    frame.style.cssText =
      'position:fixed;right:0;bottom:0;border:0;margin:0;padding:0;' +
      'background:transparent;color-scheme:normal;z-index:2147483000;';
    fit();
    document.body.appendChild(frame);
    window.addEventListener('resize', fit);
  }

  window.addEventListener('message', function (e) {
    // Only the widget's own server, and only its open/closed message.
    if (e.origin !== serverOrigin || !frame || e.source !== frame.contentWindow) return;
    var d = e.data;
    if (!d || d.source !== 'agni-ai' || d.type !== 'state') return;
    clearTimeout(closeTimer);
    if (d.open) {
      isOpen = true;
      fit();
    } else {
      // Let the panel's closing animation finish before shrinking the frame.
      closeTimer = setTimeout(function () { isOpen = false; fit(); }, 300);
    }
  });

  // Wait until the page itself has loaded so the widget never slows the page down.
  if (document.readyState === 'complete') build();
  else window.addEventListener('load', build);
})();
