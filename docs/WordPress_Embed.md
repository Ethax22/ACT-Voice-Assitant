# Putting Agni AI on the college WordPress site

Written 2026-12-14. The college's site is a basic WordPress site on a shared host
(dreamtree). Shared hosting cannot run the bot (it needs Python services, websockets and
HTTPS ports), so the bot stays on **its own server** (the Azure VM today) and the
WordPress site only loads **one line** from it.

```
visitor's browser ──▶ college WordPress page ──(one <script> line)──▶ embed.js on the AI server
                                                                          │ adds an iframe
                                                                          ▼
                                      widget + chat + voice, all served by the AI server
```

Nothing is installed on the WordPress host, and no key is on the WordPress side.

## The snippet

```html
<script src="https://AI_DOMAIN_HERE/embed.js" async></script>
```

`AI_DOMAIN_HERE` is the address of the AI server, for example `agni-ai.<our domain>`
(a subdomain we point at the VM's IP; recommended over the
`*.cloudapp.azure.com` name, which is long and changes if the VM is rebuilt).

What it does: after the page has finished loading it adds a small fixed frame in the
bottom-right corner showing the "Voice chat" button; the frame grows when the visitor
opens the panel. It is an iframe on purpose: the WordPress theme's CSS and scripts cannot
change the widget, and the widget cannot change the site.

## Putting it on every page (WordPress side)

Pick one:

1. **Plugin (easiest, survives theme updates).** Install *WPCode* (or *Insert Headers and
   Footers*), open its "Header" box, paste the line, save.
2. **Theme file.** Appearance → Theme File Editor → `header.php`, paste the line just
   before `</head>`. Do this in a **child theme**, or a theme update will erase it.

Afterwards:
- If a caching or speed plugin (WP Rocket, Autoptimize, LiteSpeed...) combines or delays
  scripts, **exclude `embed.js`** from it and clear the cache. Symptom if you do not: no
  button appears.
- Browsers only allow the microphone on **HTTPS** pages; the college site and the AI
  server both have to be HTTPS.
- If the site sends a `Permissions-Policy` header, it must not block `microphone` for the
  AI server's address. A default WordPress does not send one.

## AI server side (done once by us)

1. **DNS.** We host the services, so the address is one **we** control (a subdomain of our
   own domain pointed at the VM's IP), not one the college has to create. The college only
   pastes the `<script>` line. (The admin board, planned on Render, Vercel or Railway, is a
   separate site; it does not change the embed.)
2. **nginx.** Use `ACT-Calling-Agent/deploy/nginx/act-agent-public.conf`: replace
   `AI_DOMAIN_HERE` and `COLLEGE_DOMAIN_HERE`, install it as the site config, run certbot
   for HTTPS. Compared with the test copy it removes the site-wide password from the
   widget routes (a password would block every visitor), keeps the password on `/test`,
   and lets **only the college's website** frame the widget (`frame-ancestors`).
3. **Widget files.** `sudo cp -r ~/ACT-Voice-Assistant/widget/. /var/www/agni-widget/`
   (this now includes `embed.js`).
4. **Origin allow-list.** In `rag-backend/.env` and `voice-pipeline/.env` set
   `WIDGET_ALLOWED_ORIGINS=https://AI_DOMAIN_HERE` (the widget's own address, since the
   iframe makes its calls from there, not from the WordPress page), then restart both
   services. Today it defaults to `*`.
5. **Credit limits.** With no password, every visitor spends vendor credits. The limits
   from 2026-10-22 (20 chats a minute per address, 4 calls at once, 15-minute cap) are
   on by default; confirm none is set to 0 in the VM's `.env` files.

## Testing before the real site

The snippet can be tried on any page that is allowed to frame the widget (the
`frame-ancestors` list), so test on the real WordPress site with the snippet added **only
to one page** first (WPCode can limit a snippet to a page), then switch it to "whole site".
Checklist on desktop and a phone: button appears; panel opens/closes; typed question gets
an answer; voice call asks for the microphone and speaks; closing the panel mid-call; page
still scrolls and its links still work.

Locally checked on 2026-12-14 with a mock page on a different origin: button shows alone
on a transparent background, the panel opens and the frame resizes, collapsing shrinks it
again, and the panel fits a 375-px-wide phone. Also checked the same day on a real
WordPress (latest, via WordPress Playground, default block theme) with the snippet printed
in `<head>` by a `wp_head` hook, the same effect as WPCode's Header box: the button shows,
the panel opens and collapses, the page still scrolls, no console errors. WordPress's own
floating search button sits in the same corner and is covered while the panel is open.
**Not yet checked:** the college's actual site and theme, a real microphone through the
iframe, and the live server over HTTPS.

## Things to know

- The embed covers a 240×110 px corner while closed (420×720 open); page content under
  that corner cannot be clicked. Fine for a footer-less corner; tell the web team if the
  site has something important there.
- The four topic pictures were shrunk from 1.9 MB each to ~90 KB (they show at 44 px).
- Moving the server later means changing that one `src`; nothing else on WordPress.
- The college must be told the widget sends chats and voice to Sarvam and Cartesia
  (already accepted for student records, see CLAUDE.md) and that transcripts and call
  audio are kept for 90 days. A privacy line on the site is their call.

## Test run on the Azure server, 2026-12-14

Pushed both repos, updated the VM, and swapped nginx to the public config (the old config is saved on the VM as
`~/nginx-act-agent.backup-20261214-171543`). `WIDGET_ALLOWED_ORIGINS` on both services is the Azure address;
`VOICE_MAX_SESSIONS=10`. The page may be framed only by `http://localhost:9400` and `http://127.0.0.1:9400`
(**temporary test origins**: the college's domain must be added to `frame-ancestors` in
`/etc/nginx/sites-available/act-agent` before the real site loads the widget, and the two test origins removed).

Checked from a local WordPress (WordPress Playground on port 9400, snippet in `<head>`) loading everything from the
Azure server over HTTPS: button and panel appear, typed question answered, `embed.js` and the widget load with no
password, `/test` still asks for the password, a voice websocket from the allowed origin connects and streams the
greeting, and one from another origin is refused (403). **Confirmed by Prakash the same day:** a voice call with a real microphone through the iframe works.
**Not checked:** a voice call on a phone, a phone-width view against the live server, the college's own theme and
caching plugin.
The server has no site password while this config is in place.
