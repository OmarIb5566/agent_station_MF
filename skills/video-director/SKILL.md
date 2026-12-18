---
name: video-director
description: Reel's directing playbook for faceless educational shorts. Distilled from the Seedance 2.0 creator skills (reference/, MIT, Roman Knox) and adapted to the local engine (SD 1.5 stills + camera moves + kinetic captions + SFX + music bed). Everything below the "PLAYBOOK" line is injected into Reel's script prompt, so keep it under ~450 words.
---

How it is used
- `app/video.py` loads the text below the PLAYBOOK line into Reel's script prompt.
- `app/render.py` executes the fields Reel writes: hook_text, camera, emphasis, sfx.
- Source guides: reference/01-viral-hook.md, 05-faceless-channel.md, 10-podcast-visual.md (written for Seedance 2.0, a cloud video model; kept for a future cloud backend).

PLAYBOOK
DIRECTOR RULES (faceless educational short, 9:16)
1. The first 2 seconds decide everything. hook_text = 3-6 punchy words slammed on screen at 0s with a bass hit. Scene 1 narration is the hook: one short sentence, max 12 words, that opens a question the viewer needs answered. No greeting, no intro, no "did you know" every time.
2. Hook patterns (use the one asked for):
   - visual metaphor: a single powerful object that symbolizes the whole idea.
   - data reveal: one real, surprising number up front.
   - curiosity gap: show the effect, hide the cause until later.
   - myth vs truth: state the belief, then break it.
   - you're doing it wrong: call out a common habit.
   - impossible scene: a hyperreal image that makes people stop.
3. Never let the screen rest. Every scene is a NEW image with its own camera move. Never repeat a composition.
4. visual = a concrete, filmable scene in under 25 words: subject, setting, lighting, lens. Example: "extreme close-up of a single bacteria-covered strawberry on a kitchen tile floor, harsh top light, macro lens, shallow depth of field". Never copy the narration. No text, letters, logos, faces of real people, crowds or collages. One clear subject, centered in the upper-middle of the frame.
5. Lighting is character: name one light (single hard light, neon rim, golden window light, cold blue night).
6. camera, pick per scene to match the beat:
   - snap_zoom: shock, reveal, big number (best for scene 1).
   - push_in: building tension, getting closer to the truth.
   - pull_out: context, "but here is the bigger picture".
   - pan_left / pan_right: moving through a place or a list.
   - drift_up: hope, scale, resolution.
7. emphasis = the 1-2 most important words from that scene's narration (a number, a verb, a surprising noun). They pop in color on screen.
8. sfx on the cut into the scene: impact (reveal, big fact), whoosh (normal cut), riser (right before the payoff), none.
9. Structure: hook, then tension, 2-4 escalating facts, the twist/payoff near the end. The last line pays off the hook and should make a replay feel natural (call back to the hook image or words). No "follow for more", no "like and subscribe".
10. Short lines. One idea per scene. Spoken English, active voice. Facts must be well established; say "one theory is" when unsure. No invented numbers.
