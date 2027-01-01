---
name: images
description: Generating and editing images with effective prompts
triggers: immagin|disegn|illustrazion|foto di|logo|sfondo|wallpaper|ritratto|genera .* (figura|quadro)|scontorn|\bimages?\b|picture|\bdraw(ing|n|s)?\b|illustration|photo of|portrait|generate .* (figure|painting)|remove (the )?background|background image|cut ?out
---
Procedure to create or edit images:
1. generate_image: prompt in ENGLISH with this structure: main subject, action/pose, setting, style
   (photo, watercolor, 3D render, flat vector...), lighting, framing, colours. Example: "a red fox sitting
   on a mossy rock in a misty pine forest, soft morning light, shallow depth of field, professional wildlife photo".
   - size only if requested: landscape 1024x576, portrait 576x1024, large square 1024x1024
   - text in the image: only a few words in quotes; otherwise add "no text"
   - for a consistent series repeat the style and the description of the subject in every prompt; to vary change seed
2. Check the result with analyze_image when correctness matters (number of objects, lettering, anatomy);
   if it is not right, improve the prompt (more specific) and regenerate: at most 3 attempts, then show the best one.
3. Edits: edit_image(path, prompt in English that describes the RESULT, strength 0.3 retouch ... 0.8 strong
   change). To change a single area use region [left, top, right, bottom] in percent (find the area with
   analyze_image). Enlarging: upscale_image. Removing the background: run_python with rembg, save a PNG in outputs/.
4. Precise operations (cropping, resizing, collage, exact lettering): run_python with Pillow, not the model.
5. Final answer: one line about what the image shows; the file already appears in the chat.
