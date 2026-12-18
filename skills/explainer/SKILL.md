---
name: explainer
description: Reel's playbook for stick-figure explainer shorts (code-drawn scenes, see app/illustrate.py). Modeled on a 72s "how did ancient people make maps?" short the owner picked as the quality bar.
---

# Explainer playbook

How it is used: everything after the PLAYBOOK line is injected into Reel's script prompt. Keep it under ~300 words
(qwen3 runs with num_ctx 4096). Reel only writes narration, a headline and a layout with slots per scene;
app/illustrate.py draws it, so text is always spelled right and the mascot is consistent.

Owner's bar for "good enough" (agreed 2026-12-15, draft): question hook with headline on screen in 0.5s,
45-75s, 15-20 scenes, every image explains its line with labels, the arc below, verified facts, natural voice,
"would I watch to the end".

PLAYBOOK
ARC (follow it in order):
1. HOOK: a curiosity question a normal person has wondered about. Headline = the full question (up to 7 words).
2. OBSTACLE: what made it hard or what they did NOT have (layout crossed_out).
3. 3-5 STEP REVEALS: one concrete idea per scene, in order, each building on the last.
4. PATTERN INTERRUPT in the middle: layout talk, say "WAIT...", narration like "But here's the fascinating part."
5. BIG REVEAL: the most surprising verified fact (big_number if it has a number).
6. HONEST TWIST: a limit or a mistake (e.g. "they weren't always accurate").
7. PAYOFF: answer the hook in one line. End on the answer, no "follow for more".
HUMOR (this is what keeps people watching):
- Every 3rd scene gets a "gag" that fits the line: bonk (something falls on his head), sweat (nervous), shock, sparkle (something impressive), mindblown (big reveal), zzz (boring old way), sidekick (the cat comments).
- The cat sidekick is a sarcastic skeptic. Its "quip" is max 3 words: "GREAT PLAN...", "NOPE.", "SAME.", "SHOW OFF."
- Narration jokes: playful exaggeration and self-aware asides about people, never about the facts (style only, never copy: "Spoiler: it did not go well.").
RULES:
- Narration: ONE spoken sentence per scene, 11-16 words, every scene says something NEW, plain words a 12-year-old gets. Talk to the viewer.
- Headline: 2-5 words, the point of the scene, NOT a copy of the narration. ALL CAPS.
- Pick the layout that EXPLAINS the line. Vary layouts, never the same one 3 times in a row.
- Props must come from the icon list. Labels and tags: 1-2 words each.
- big_number text must be a number that is in the FACTS. Every fact must come from the FACTS list. Never invent numbers, names or dates.
