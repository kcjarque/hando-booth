# Three-sided review: v6.8
Date: 2026-12-25 · Baseline: v6.7 (commit 313e57b, live) → v6.8 (branch `team-v68`) · Deployed 2026-12-25 on the owner's yes, before the iPad check below

Three people looked at the booth: a **user** (a lola with a child, a hurried group, guests on their phones, the booth owner), a **tester** for each half of the app, and the **developer** who fixed what they proved. Then the user and both testers checked the fixed version again and scored it.

## Verdict
**Ready to deploy, after one check on the client's own iPad.** The average went from 5.9 to 8.6 out of 10. No screen is below 8 now. No known bug loses a photo, mixes two guests or mixes two events.

The one thing to try on a real iPad first is video: record one sideways and one upright, and look at the result. On the overloaded test computer, 2 of 3 recordings came out black, and the one file checked had sound only. Whether an iPad can do the same is not known. The booth now notices a video without a picture and asks the guest to record again.

## Scorecard (the user's own scores, same strictness both times)
| Screen | v6.7 | v6.8 | What was wrong |
|---|:-:|:-:|---|
| Home | 8 | **8** | Switching off the last layout left Admin and Home disagreeing. "BOOTH" vanished on a dark background |
| Camera | 7 | **9** | The countdown sat on the faces. A double tap on Retake gave a black camera |
| Looking good | 4 | **9** | In portrait the filters were below the fold. The house icon threw the photos away without asking. A frame covered faces |
| Save and QR | 5 | **9** | A second quick tap on "Get my photos" threw the session away. The last guest's photo and codes stayed up all night |
| Stickers | 4 | **9** | Off screen in landscape, piled on one spot, lost on every filter change |
| Video | 7 | **8** | Recorded the moment it was tapped. The picture broke when the iPad was turned |
| Guest's phone page | 7 | **9** | The photo opened as a bare picture with no button |
| Admin | 5 | **8** | Said "Everything has been sent" with Telegram switched off. Two clients' events could mix |

## Worst problems found and fixed
| | Problem | Found by |
|---|---|---|
| Critical | With a slow upload, the next guest could be shown the last guest's video QR code | A1 |
| High | The last guest's video kept playing, with sound, after Start over | A2 |
| High | Two quick taps on "Get my photos", or one on the house icon, threw the photos away | U1, U2 |
| High | Typing the next client's event name over the old one mixed both clients' photos | U7, B8 |
| High | With no Telegram token, Admin still said everything had been sent | U6, B9 |
| High | One layout switched on: after a refresh, photos printed at the wrong size. "Reset" turned every layout into 4 x 6 | B1, B2 |
| High | Refreshing while a photo was uploading lost the guest's copy | B10 |
| High | Stickers: off screen in landscape, resize deleted them, a new filter wiped them | A4, A5, A6, U5, U9, U10 |
| High | A double tap on a photo to retake it gave a black camera | A3 |
| Medium | A long custom sound froze the booth before every photo | B18 |
| High | With guest storage down, its waiting files held up every Telegram copy, and a wrong bot token held up the guests' QR codes | round 2 |
| High | A video with sound but no picture still got a QR code | round 3 |
| Medium | After leaving during a long countdown sound, Record did nothing for the next guest | round 2 |
| Medium | A guest who walked off in the sticker screen or a retake left no copy behind | round 2 |
| Medium | Old claim links could run someone else's code on the booth's address | B24 |

First round: 73 findings (user 24, testers 22 and 27, some of them the same bug seen twice). All were fixed except the ones listed under "Left as it is" and "Client's call". Second round, on the fixed version: the testers confirmed those fixes and found about 25 more, mostly small. The two serious ones are in the table above. All are fixed and tested, except the leftovers below. A short third look by the user gave the scores above and found the video problem.

**Update rehearsed:** v6.7 with its offline copy → v6.8 published → one refresh gives v6.8 with all settings kept → internet off → the booth opens and takes photos.

## Test results
| Suite | Result |
|---|:-:|
| `tests/regression.py` (features) | 137 / 137 |
| `tests/robustness.py` (failures, 40 guests in a row) | 30 / 30 |
| `tests/webkit/run.sh` (Safari's engine) | 17 / 17 |

## Left as it is, on purpose
- The GIF on the booth's own screen holds its last photo a little longer (A21). The file guests get is even.
- The booth open in two tabs on one iPad can send a waiting file twice. A lock would fix it, but an iPad can freeze a background tab that holds the lock, and then nothing would be sent.
- The × on a sticker in Admin acts without asking.
- Three frames (Classic, Neon, Party) look alike as small pictures.
- Video is recorded at the size the camera gives by default (A22). Asking for a sharper one could slow an older iPad, so it needs a test on the client's iPad first.

## Client's call
- "2 copies" and "4 copies" on the home cards: the booth does not print, so guests may ask where the copies are.
- "Add a photo from this iPad" is on by default and opens the iPad's own photo library to guests. It can be switched off in Admin → Booth → Features.

## Not verified
- A real iPad: turning it while recording, a full event evening, and the new question boxes under a real finger.
- Real Telegram and Supabase traffic. Both are faked in every test, so nothing reached the client's chat.
- iPads set to a language other than English (S4: the front camera may not be mirrored), and guests who open the code inside Facebook or Messenger's own browser (S1).

---

# Robustness audit — v6.6
Date: 2026-12-24 · Baseline: v6.5 (commit e25f619, live) → v6.6 (branch `robust-v66`) · No feature changes

## Verdict
**Ready to deploy.** Every weak point found below is fixed and has its own failure test. Two things outside the code still hold the booth back: the exposed Telegram token and admin password (Security), and a check on a real iPad.

## Scorecard (before → after)
10 = no known weakness left, and proven in Safari's engine. 9 = the same, but one part can only be proven on a real iPad or with the real service.

| Area | Before | After | What was wrong | Proof |
|---|:-:|:-:|---|---|
| Opening the booth | 2 | 10 | One slow outside host stopped it from opening. A refresh without internet gave a dead page. One damaged setting crashed it | NET1, NET3, NET4, SET1 |
| Camera | 3 | 9 | Could hang on "Starting camera…" for good. Did not come back after sleep. Could take the same frozen picture for every shot | CAM1–CAM7 |
| Photos | 4 | 10 | Continue right after a filter saved the photo without it. Mirror then leaving put the last guest's photos in the next session | TG4, TG5, PRIV1, EDIT1 |
| Video recording | 3 | 9 | Every clip lost its last ~0.7 s in Safari. A recorder that failed to start gave no message | REC1, REC2, WebKit |
| GIF and QR codes | 4 | 9 | Both depended on outside hosts. A QR that failed never came back by itself | NET2, NET5, GIF1 |
| Telegram archive | 4 | 9 | One stuck file blocked all the others. After iPad sleep nothing was sent until a refresh. Strips could arrive with blank slots | TG1–TG6, DAY1 |
| Event download | 4 | 9 | Files that missed their upload were never added. The list was lost when storage was full | NET6, SET2 |
| Long event day | 6 | 9 | 32 MB of picture memory left behind per guest. The iPad could sleep, or clear the booth's data | DAY1, DAY2, SET3 |
| Guest phone page | 6 | 9 | The button stayed dead on a weak signal | SAVE1 |
| Security | 4 | 4 | Not code. Telegram token and admin password are still exposed | B2, B3 below |

## Test results
| Suite | v6.5 | v6.6 |
|---|:-:|:-:|
| `tests/robustness.py` (failures) | 2/30 | 30/30 |
| `tests/regression.py` (features) | 68/68 | 68/68 |
| `tests/webkit/run.sh` (Safari's engine) | recordings lose their ending | 17/17 |
| 7 screens in 2 orientations, against v6.5 | | 14/14 pixel-identical |

## Not verified
- A real iPad: camera after real sleep, a full event day, and Add to Home Screen.
- Real Telegram and Supabase traffic. Both are faked in every test, so nothing reached the client's chat.
- Older iPads without H.264 encoding: simulated only.

## Still open
- B2 and B3 (below): new Telegram token, new admin password.
- M6: logos, frames and sounds share about 5 MB of iPad storage. A full storage is now reported instead of failing silently, but the limit is the same.
- M1, M8, L1 (below): unchanged.

---

# Production Review — PNG Booth (hando-booth)
Date: 2026-10-24 · Reviewer: Claude · Scope: launch gate, every feature, scored 1–10
Baseline: v5.20 (commit b217585) → v6.0 (uncommitted working tree)

## Verdict
**NOT CLEARED, two steps from CLEARED.** All code-level blockers are fixed and covered by a 27-check regression suite (the original v5.20 code passes 2 of the 18 bug checks; v6.0 passes all 27). Guest links are live on Supabase and verified end to end (2026-10-24). Two steps remain, and neither can be done in code:

1. **Rotate the Telegram bot token** in @BotFather. Every QR shown so far contained it, so anyone who scanned one can still use it.
2. **Pick a new admin password.** `hando2025` is readable in the public repo.

## Executive summary (plain language)
The booth works, but it had about a dozen bugs that made it feel unreliable. Leaving a recording didn't really stop it. Retake All sometimes kept old blank slots. Going back and forth uploaded the same photo three times. Refreshing brought back the previous guest. Videos never reached Google Drive. On an iPad held sideways, the Start button was off the screen. All of these are fixed and each has an automated test. The bigger problem was privacy: every QR code contained the key to your Telegram chat and stopped working after an hour. QR codes now point to permanent, keyless links in Supabase Storage. That needs one setup step from you before it goes live.

## Scorecard (before → after)
A 10 means no open Critical, High or Medium item for that feature. Device-only behavior is listed under "Not verified".

| # | Feature | Before | After | What changed |
|---|---------|:-:|:-:|---|
| 1 | Home / layout picker | 4 | 10 | Safe centering. 4 columns when all 7 layouts are on. Card height capped in landscape. Logo and Start fit at 9 iPad sizes in both orientations |
| 2 | Photo capture + countdown | 4 | 9 | X now works during a countdown and cleanly cancels. "Starting camera…" state. Camera failure stays on home. Solid shutter. Readable countdown label |
| 3 | Video recording | 3 | 8 | Double-tap guard. Frame guide equals the recorded 16:9/1:1/9:16 area. Leaving mid-recording discards it. Error path finalizes once. Empty recordings handled |
| 4 | Preview, filters, retake | 6 | 9 | Retake All after a cancelled single retake now takes a full new set. Continue pinned on screen |
| 5 | Save screen + GIF | 5 | 9 | Uploads happen once per version of the photo/GIF. Overlapping GIF encodes can't overwrite each other. Get Photo pinned on screen |
| 6 | Sticker editor | 6 | 8 | Save pinned on screen. An edit is a new photo version, so it is uploaded |
| 7 | QR sharing (guest links) | 2 | 9 | Permanent Supabase Storage links, no secrets, verified live end to end. Uploaded in the background so the QR is usually ready instantly. "Tap to retry" on failure. QR codes always fully on screen. Keep-alive prevents free-plan pausing |
| 8 | Telegram archive | 5 | 8 | Once per version. No longer used for guest links. Token still needs rotating |
| 9 | Google Drive archive | 3 | 9 | Videos now upload (they crashed before at any size over ~100 KB). Independent of Telegram setup |
| 10 | Kiosk session handling | 3 | 9 | Reload starts a clean guest. One cancel token across capture, countdown and recording |
| 11 | Brand | 3 | 10 | One `BRAND = 'PNG Booth'` constant: title, logo, share text, captions, email, file names |
| 12 | Admin panel | 5 | 5 | Unchanged. Password in public source. Settings per device (see M1, stack) |
| 13 | Guest claim page (`?photo=`) | 3 | 4 | Its upload path now uses Supabase (no token). Still unreachable from the current flow and has no privacy notice |
| 14 | Print | 7 | 7 | Unchanged. Not tested on a printer |
| 15 | Favicon / app shell | 2 | 10 | SVG favicon + 180px apple-touch-icon. No 404s |

UI dimensions (ui-ux-ultra): Function 4 → 9 · Persuasion 6 → 7 · Craft 6 → 8 · Engineering UX 3 → 9 · Direction 7 → 8

## Blockers (open)
- [B1] ~~Supabase project not created~~ **Done 2026-10-24.** Restored the paused `hando-booth` project (HandoCrafted org, Tokyo, free plan). Applied `supabase/booth-storage.sql`. Wired the URL and public key into `index.html`. Live rule test passed 8/8: guest upload allowed and its link opens; wrong path, HTML, list, overwrite and delete all refused; keep-alive answers. A live end-to-end photo and video session gave 3 QR links, each opening with status 200 and the right file type.
- [B4] ~~Old `photos` bucket exposed~~ **Locked down 2026-10-24.** Dropped its anon list and anon upload policies. Verified with the public key: listing returns `[]`, uploads are refused (403), and an old guest link still opens (200). All 273 photos are kept. Residual: the bucket is still public, so anyone holding an exact old link can open that one file. Before the fix: It is public, has no size/type limits, and holds 273 objects (366 MB, 2026-04-05 to 05-03). Anon policies allow listing everything and uploading anything. The old anon key is in commit `7c0a86c`, so anyone can enumerate and download every guest photo. Restoring the project made this reachable again. Fix (needs your choice): at minimum drop the anon list + upload policies. Better: also make the bucket private, or delete the photos if they're no longer needed (old guest links would stop working).
- [B2] Telegram bot token exposed. It was embedded in every QR from v5.x. Fix: @BotFather → /revoke, then paste the new token in Admin on each iPad.
- [B3] Admin password `hando2025` in public source (`index.html`, `CLAUDE.md`). Fix (needs your choice): a new password stored only as a SHA-256 hash, or make the repo private (GitHub Pages on a private repo needs a paid plan).

## Fixed this pass (all with a regression test)
| ID | Bug | Proof before → after |
|---|---|---|
| C1/C2 | QR = Telegram URL with bot token, expires ~1h | QR text now `…/storage/v1/object/public/booth/<date>/<uuid>.jpg`. Test asserts no `telegram`/`/bot` in any QR |
| C3 | Home: logo -334px, Start off-screen (landscape) | logo top 64px, Start bottom 672px at 1180x820 |
| C4 | No way to cancel a capture: the countdown layer swallowed taps on X. The capture loop also had no cancel | Taps pass through. X cancels, stays home, 0 photos |
| C5 | Double-tap Record → hidden 2nd recording replaced the video | Recorder inactive, blob unchanged |
| H1 | Back→Continue re-uploaded photo+GIF+Drive (9 uploads/guest) | 3 → 3 (5 with guest links). A changed filter uploads exactly once more |
| H2 | Reload restored the previous guest and re-uploaded | Reload → clean home |
| H3 | Video frame guide 0.654 vs recording 1.778 | 1.778 vs 1.778 |
| H4 | Drive: every video failed (call-stack overflow, then a MIME-comma bug in my first fix) | 4 MB video with real recorder MIME uploads in full |
| H5 | "Hando" vs "PNG Booth" | Title/logo/all strings PNG Booth |
| H6 | Continue / Get Photo / Save below the fold on iPad | Pinned bar. QR screens size the photo so QR codes are fully visible |
| H7 | Retake one photo → X → Retake All gave 1 photo + 2 blanks (live site) | 3/3 photos |
| H8 | Leaving mid-recording jumped to the video preview ~10s later | Stays home |
| M2 | Countdown label ~10px, light on live video | Large, on its own backing |
| M3 | Camera failure still opened the black camera screen | Stays home with guidance. Start button re-enabled |
| M4 | Recorder error dropped the blob | Single finalize path |
| M5 | No favicon | Icon + apple-touch-icon |
| M7 | Shutter: pale ring on white | Solid brand disc + ring |

Correction to the earlier MVP_REVIEW.md: "X mid-countdown leaves a ghost session" was reproduced with a scripted click that goes through overlays. A real tap on X during a countdown was blocked by the countdown layer, so the real bug was "can't cancel once started". It is fixed either way, and the test now uses real pointer clicks.

## Open (Medium / Low)
- [M9] ~~Free-plan pausing~~ **Fixed.** The project pauses after ~7 days idle, which is likely why v5.5 left Supabase. A daily Vercel cron (`keepalive/`, project `conex1/png-booth-keepalive`, 03:17 UTC) calls `keepalive()`. Verified: cron registered, and a cron-triggered run logged `[keepalive] 200`. (The GitHub Actions route was dropped: this Mac's GitHub token can't push workflow files.)
- [M1] Guest bucket accepts uploads from anyone holding the public key. The damage is limited: only `YYYY-MM-DD/<uuid>.<ext>` paths, 50 MB cap, image/video types only, no list/overwrite/delete. Proper fix: a server route that issues signed upload URLs (see Stack).
- [M6] Admin settings live per iPad in a 5 MB browser store. Big custom sounds or logos can still fill it.
- [M8] No retention: guest photos stay in storage forever. The Philippine DPA expects a stated retention period. Fix: a scheduled deletion (e.g. 30 days) plus a one-line notice near the QR.
- [L1] Dead code: `doGetVideoQR`, `_uploadVideoToGallery`, intake modal (`showGetPhotoModal`/`submitIntake`/`doGetPhoto`), claim page. Left in place. Recommend removing in a separate change.
- [L2] Email `reply_to: hello@handobooth.com` and the Drive script's folder name "Hando Booth" were left as they are (they're addresses/paths, not display text). Change them if the domain or folder should move.
- [L3] Frame overlays are still hidden (`display:none`), as before.

## Test suite
`tests/regression.py`: 27 checks, real Chromium, fake camera + mic, with Telegram, Drive and Supabase mocked at the network layer.

| Run | Result |
|---|---|
| v6.0 (this tree) | 27/27 pass |
| v5.20 (HEAD), same checks | 2/18 bug checks pass (the guest-link checks didn't exist for it) |

## Not verified
- Real iPad Safari: audio unlock, MediaRecorder MP4, camera switching, `100dvh` with the toolbar. Test one full session of each layout on the booth iPad before the first event.
- Real Telegram, real Apps Script, real EmailJS. All mocked here. (Supabase verified live.)
- Android Messenger playback of the GIF link. The old flow sent guests a Telegram-converted MP4 for the GIF. The new GIF QR serves the GIF itself (saves as an animated GIF on iOS/Android). Check that Messenger keeps it animated.
- Printing, the sticker editor's pinch/rotate on touch, and the admin screens beyond opening them.

## Stack recommendation: do you still need Next.js + Vercel + Supabase?
**Not to stop the bugs, and not before your next events.** Every bug found was a state/flow bug inside the booth page, and those are now fixed with tests guarding them. A rewrite would not have fixed the iPad-specific behaviors (camera, audio, recording, GIF); those are browser limits on any stack. Supabase is now in, as storage, without changing how the booth is hosted.

**Move to Next.js + Vercel + Supabase when you want any of these.** They need a server, and the static page can't do them safely:
1. A real admin login (not a password in the page) and one settings record shared by every iPad, instead of setting up each device.
2. Locked-down uploads: a server route that issues one-time signed upload URLs (closes M1).
3. The Telegram token kept server-side, a client gallery per event, and automatic deletion after N days (closes M8).
4. Multiple booths/events/clients managed from one dashboard.

Suggested path: run v6.0 at the next events. When one of the four items above becomes a need, rebuild the shell (admin, settings, gallery, uploads) in Next.js and carry over the capture engine: filters, composite, GIF, recorder, and the iOS audio and camera workarounds documented in CLAUDE.md.
