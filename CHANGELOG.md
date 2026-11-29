# Changelog

## 0.1.1 (unreleased)

- Requires `talksign[video]>=0.2.1`. The idle lookup and idle-clip download start when the session starts,
  and the idle clip's first frame is shown while the rest downloads: in offline tests the avatar appears after
  ~8 frames (~0.27 s) instead of ~86 frames (~2.9 s) of plain background. `source_options={"poster": ...}`
  (image bytes, RGB array or URL) shows the avatar from the very first frame.

## 0.1.0 (unreleased)

- Requires `talksign>=0.2.0`: the avatar's idle loop is fetched at start (one free call).
- First release: `TalksignVideoService` signs the bot's replies with a Talksign Echo 2.0 avatar
  (`OutputImageRawFrame` at 30 FPS, idle loop, interruption, all frames passed through). Targets Pipecat 1.17.
