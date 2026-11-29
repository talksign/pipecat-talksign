# Changelog

## 0.1.0 (unreleased)

- Requires `talksign>=0.2.0`: the avatar's idle loop is fetched at start (one free call), so the avatar
  appears as soon as its idle clip has downloaded (about 3 s after start in staging tests; plain background
  until then).
- First release: `TalksignVideoService` signs the bot's replies with a Talksign Echo 2.0 avatar
  (`OutputImageRawFrame` at 30 FPS, idle loop, interruption, all frames passed through). Targets Pipecat 1.17.
