# @dataaitelugu cast v2

Original cast, richer detail (ink outlines, expressive eyes/brows, detailed
hair/clothing, shading), approved 2026-12-25. SVG assets here are the source
of truth for animation; Figma v1 file: https://www.figma.com/design/Vq7wwFPUTQTZgwc6CbzGz7
(file `dataaitelugu-cast`) — import these SVGs there to edit, then re-export.

| id | character | role |
|---|---|---|
| raju | Raju | fresher hero, concepts + job hunt |
| amma | Amma | home, everyday AI |
| kirana_uncle | Kirana Uncle | local business, agency stories |
| priya | Priya | friend/colleague, tech + news |

Rules: same face/hair/outfit colours in every reel and series. Only expression
(happy/surprised/confused/serious/excited), pose and setting change.
SVG groups are layered for animation: legs, arm-left, arm-right, body, head,
hair, eyes, hand. engine/characters.py tags the eyes group for blinking and
hides static brows/smile; the renderer overlays emotion brows + mouth.
