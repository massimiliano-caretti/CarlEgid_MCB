# Tool review: media, personal, formats, professional, computing

Phase 3 of the tool-definition migration (docs/TOOL_MODEL.md "Writing descriptions and schemas"), TODO TM-4: every
Tool under engine/tools/media, engine/tools/personal, engine/tools/formats, engine/domains/professional and
engine/domains/computing (125 ratcheted tools; plus schedule_reminder in engine/integrations/channels/common.py,
which shares schedule_task's `schedule` catalogue: its row, and those of the setting-gated personal tools, are in core.md "Tools outside the review groups"). Every description, operation summary and property text was
checked against run() and the code it calls (branch tools-review-media2), then trimmed under the schema-token
ratchet (AR-23, branch tools-review-media3).

Description-lint findings of these tools (tests/support/tool_description_baseline.json): **370 before, 0 after**.

Schema tokens (estimator of engine/llm/context/context_builder/, tests/unit/tools/framework/test_schema_tokens.py),
these 125 tools: **main 34,669; first rewrite 63,450 (+83%); trimmed 33,121 (-4.5% vs main); after the owner's
decisions of 2026-10-15 (main 83b701a1) 34,710 (+0.1%)**.

| Set | main | first rewrite | trimmed | after the owner's decisions |
|---|---|---|---|---|
| default_tools | 44,596 | 64,029 | 43,692 | 43,683 |
| hot:conversation | 4,546 | 5,642 | 4,328 | 4,328 |
| hot:coding | 5,523 | 5,744 | 5,512 | 5,512 |
| domain:business | 7,510 | 15,524 | 7,370 | 8,376 |
| domain:finance | 5,142 | 9,297 | 5,068 | 5,162 |
| domain:legal | 5,762 | 8,214 | 5,347 | 5,848 |
| domain:julia | 3,090 | 4,344 | 3,053 | 3,053 |
| domain:security | 2,283 | 4,127 | 2,136 | 2,136 |
| domain:sysadmin | 2,678 | 3,747 | 2,465 | 2,465 |
| domain:presence | 3,625 | 5,794 | 3,448 | 3,448 |
| specialist:email | 1,045 | 1,748 | 1,045 | 1,037 |
| specialist:media | 3,661 | 5,087 | 3,502 | 3,502 |

Every other agent set is at or below main as well; above main after the owner's decisions: domain:business
(+11.5%, approved) and domain:legal / domain:finance (within the ratchet's 2%).

## How the size came back

- Tool descriptions: what the tool does, when to use it, the limits the model must know; result-shape prose, how-to
  text, program lists and cross-references removed. Corrections of false claims kept.
- Property descriptions of a few words; clamps stated briefly ("1-50, clamped"), the defaults the code applies in
  `default`.
- Operation catalogues (engine/tools/framework/operations.py): the detailed property schemas (nested shapes, enums,
  long descriptions) live in the catalogue, shown by find_tools '<tool> <operation>' and merged back for validation;
  the model-facing properties are brief (operations.brief_properties). New catalogues: schedule_task (`schedule`
  on schedule_type), create_daw_project (format), legal_letter (kind), medical_image, the julia / security / sys_fix
  tools, and the flat format tools (fiscal, finance, pim, legal_documents).
- Five flat catalogue tools (business_calc, business_crm, fin_rates, legal_source, legal_employment): first trimmed
  to a discriminator-only schema with the argument names in the description; the owner's decision of 2026-10-15
  put the argument names back in the model-facing schema (operations.typed_brief_properties: name, type, short
  description; bounds / enums / detail stay in the catalogue and in validation) and took them out of the
  descriptions. To check in the live tool-choice evaluation (TM-7).
- TM-5: enums and bounds the code maps, clamps or ignores were removed (format / export lists, action fallbacks,
  view fallbacks, single-object forms run() wraps); bounds kept where run() refuses the value or would compute a
  wrong result. Where a check moved from the schema to run(), the refusal names the field and the allowed values.

## Above main (approved by the owner on 2026-10-15)

`owner_ok` entries of tests/support/schema_tokens_baseline.json for this group (tokens: main -> now):
business_plan 242 -> 596, business_content_calendar 217 -> 369, business_competitors 275 -> 341 (nested shapes typed
and described; `plan` was a shapeless object on main); business_calc 646 -> 1,022, business_crm 506 -> 567, fin_rates
191 -> 229, legal_employment 345 -> 507 (argument names visible to small models); the set domain:business 7,510 ->
8,376. legal_source (423 -> 425) and contacts_save (97 -> 98) are within the ratchet's 2%: no approval needed.

## Tests

tests/unit/tools/formats/test_formats_doc_schemas.py (117 cases), tests/unit/tools/formats/test_formats_tech_schemas.py
(64), tests/unit/tools/personal/test_personal_tool_clamps.py (156), tests/unit/tools/personal/test_personal_tool_schemas.py,
tests/unit/tools/media/test_media_tool_schemas.py, tests/unit/tools/media/test_media_formats_schemas.py,
tests/unit/domains/professional/test_professional_tool_definitions.py,
tests/unit/domains/computing/test_computing_tool_definitions.py: real calls pass strict validation, wrong shapes are
refused naming the field, clamped / defaulted values pass (and run() applies them where it runs offline), lint clean.

## Tools

Tokens: main / first rewrite / now. Lint: findings on main -> now.

| Tool | Group (module) | Tokens | Lint | Catalogue | Notable |
|---|---|---|---|---|---|
| julia_check | computing (tools) | 215 / 411 / 211 | 2 -> 0 | catalogue (action: 7) | description and property texts shortened |
| julia_perf | computing (tools) | 252 / 417 / 238 | 2 -> 0 | catalogue (action: 6) | description and property texts shortened |
| julia_pkg | computing (tools) | 249 / 495 / 244 | 3 -> 0 | catalogue (action: 10) | code fix: `packages` as "A, B" text split into a list; downloads ask |
| julia_reference | computing (tools) | 212 / 604 / 209 | 8 -> 0 | catalogue (action: 2) | code fix: rtol / atol 0 kept (was replaced by the default); language / rtol bounds in the catalogue; path_scope file_read (main) |
| julia_search | computing (tools) | 173 / 262 / 170 | 1 -> 0 | - | `where` enum removed (code falls back) |
| julia_session | computing (tools) | 175 / 341 / 167 | 1 -> 0 | catalogue (action: 3) | description and property texts shortened |
| sec_audit | computing (tools) | 166 / 304 / 164 | 1 -> 0 | - | `checks` enum removed (unknown names reported) |
| sec_hardening | computing (tools) | 126 / 270 / 126 | 1 -> 0 | catalogue (action: 2) | description and property texts shortened |
| sec_malware | computing (tools) | 132 / 295 / 132 | 2 -> 0 | catalogue (action: 2) | description and property texts shortened |
| sec_netscan | computing (tools) | 189 / 408 / 188 | 4 -> 0 | catalogue (action: 2) | `profile` enum kept in the catalogue (the code refuses others) |
| sec_password | computing (tools) | 121 / 262 / 120 | 2 -> 0 | - | description and property texts shortened |
| sec_read | computing (tools) | 164 / 314 / 158 | 2 -> 0 | - | description and property texts shortened |
| sec_vulndb | computing (tools) | 170 / 264 / 164 | 1 -> 0 | - | description and property texts shortened |
| sec_vulns | computing (tools) | 180 / 423 / 178 | 4 -> 0 | catalogue (action: 2) | `target` enum removed |
| sys_boot | computing (tools) | 67 / 142 / 65 | 0 -> 0 | - | description and property texts shortened |
| sys_config | computing (tools) | 113 / 226 / 113 | 0 -> 0 | - | description and property texts shortened |
| sys_disks | computing (tools) | 176 / 342 / 167 | 3 -> 0 | - | `mode` enum removed |
| sys_fix | computing (tools) | 804 / 894 / 615 | 7 -> 0 | catalogue (action: 19) | catalogue of the 19 fixes (action detail on demand); path_scope file_write (main) |
| sys_hardware | computing (tools) | 90 / 165 / 89 | 0 -> 0 | - | description and property texts shortened |
| sys_logs | computing (tools) | 194 / 354 / 194 | 2 -> 0 | - | `priority` enum removed; hours 0.05-336 clamped |
| sys_network | computing (tools) | 145 / 255 / 134 | 0 -> 0 | - | description and property texts shortened |
| sys_overview | computing (tools) | 85 / 179 / 85 | 0 -> 0 | - | description and property texts shortened |
| sys_packages | computing (tools) | 110 / 220 / 110 | 0 -> 0 | - | description and property texts shortened |
| sys_services | computing (tools) | 120 / 196 / 119 | 0 -> 0 | - | description and property texts shortened |
| create_dxf | formats (cad) | 488 / 1150 / 483 | 4 -> 0 | - | `units` without enum (run() refuses unknown with the list); layer colour 1-255 clamped |
| create_kicad_schematic | formats (cad) | 494 / 895 / 487 | 5 -> 0 | - | `export` without enum; nets as object or list |
| edit_kicad | formats (cad) | 354 / 649 / 343 | 3 -> 0 | - | `export` without enum; KiCad 5 refused (stated) |
| financial_files | formats (finance) | 498 / 1242 / 497 | 4 -> 0 | catalogue (action: 4) | full properties in the catalogue; brief model-facing ones |
| fiscal_files | formats (fiscal) | 534 / 2833 / 531 | 4 -> 0 | catalogue (action: 4) | invoice / F24 / transfer shapes in the catalogue (create_invoice help over MAX_HELP_CHARS: summary lists every block) |
| create_fritzing | formats (fritzing) | 485 / 770 / 476 | 5 -> 0 | - | `export` without enum |
| edit_fritzing | formats (fritzing) | 435 / 889 / 376 | 3 -> 0 | - | `export` without enum; UTF-8 only (stated) |
| convert_geo_file | formats (geodata) | 230 / 381 / 220 | 1 -> 0 | - | `formats` optional, without enum |
| create_geo_file | formats (geodata) | 318 / 1812 / 315 | 2 -> 0 | - | `formats` without enum (aliases, case, leading dot; unknown reported); item shapes compact in the description; tcx needs times |
| read_health_file | formats (health) | 510 / 639 / 498 | 5 -> 0 | - | `view` free text (other = summary); duration_s clamp stated; not a medical device |
| pdf_redaction_check | formats (legal_documents) | 584 / 780 / 559 | 9 -> 0 | catalogue (action: 2) | a single box object accepted; clean flags accept "no" / "off" / "0"; action optional |
| word_revisions | formats (legal_documents) | 515 / 829 / 488 | 3 -> 0 | catalogue (action: 3) | `view` free text (other = marked); a single edit object accepted (run() wraps it); action optional |
| edit_document | formats (document_edit) | new 2026-11-11 | - | keyword-only | Pages / Word / ODT / RTF edits as a NEW Word copy next to the source (find + replace / delete / insert, comments; tracked optional); a single edit object or a JSON string accepted; on a Mac with Pages also a .pages copy |
| sh3d_edit | formats (sh3d_edit) | new 2026-11-19 | - | keyword-only | Sweet Home 3D edits (move / rotate / resize / colour / copy / add / remove pieces, rename rooms, change or add walls) as a NEW '<name> (CarlEgid n).sh3d' next to the source; the new summary, plan and 3D view returned |
| pdf_ops | formats (pdf_ops) | new 2026-12-15, 570 | - | keyword-only; catalogue (action: 9) | RG-2 PDF toolkit on pypdf: merge / split (bookmarks kept), rotate, watermark (text or a PDF page), encrypt (AES-256) / decrypt, fill_form (+ flatten), flatten, ocr (pdftoppm + Tesseract in the sandbox); a NEW file beside the input unless output; replacing asks and is undoable (restore point, atomic write); passwords redacted |
| pdf_info | formats (pdf_ops) | new 2026-12-15, 108 | - | keyword-only, read-only, on mcp-serve by default | RG-2 a PDF's pages, encryption, bookmarks, form fields (kinds, values, options, read-only / required), XFA, pages without a text layer; password redacted |
| artifact_data | artifacts (artifact_data) | new 2026-11-15, 756 | - | collections / get / list / query / set / update / delete / batch | an artifact's shared document database (docs/ARTIFACTS.md §4); limits and if_version of runtime/db.py; refused unless the user may open the artifact and it declared db; result fenced as untrusted |
| artifact_comments | artifacts (artifact_comments) | new 2026-11-15, 249 | - | list / reply | an artifact's comment threads (anchor, resolved, for the assistant); replies as the assistant; refused unless the user may open the artifact and it declared comments; result fenced as untrusted |
| legislation | formats (legislation) | 230 / 263 / 229 | 0 -> 0 | - | description and property texts shortened |
| anonymize_dicom | formats (medical_imaging) | 380 / 681 / 377 | 9 -> 0 | - | mask_regions width / height minimum removed (run() refuses non-positive, naming the field) |
| medical_image | formats (medical_imaging) | 525 / 894 / 519 | 6 -> 0 | catalogue (action: 3) | full properties in the catalogue; count 1-16 clamped, default 9; `formats` without enum |
| calendar_contacts | formats (pim) | 414 / 1686 / 394 | 6 -> 0 | catalogue (action: 4) | recurrence freq accepts secondly / minutely / hourly (ics accepts them; hourly was refused); events / contacts: array or JSON text |
| mail_archive | formats (pim) | 287 / 433 / 283 | 3 -> 0 | catalogue (action: 4) | brief properties, catalogue detail |
| read_slide | formats (scientific_files) | 333 / 432 / 289 | 0 -> 0 | - | description trimmed |
| digital_signature | formats (signatures) | 361 / 490 / 357 | 2 -> 0 | - | `action` free text, default verify |
| pct_check | formats (signatures) | 248 / 356 / 229 | 3 -> 0 | - | `action` free text, default envelope |
| pec_mail | formats (signatures) | 243 / 371 / 241 | 3 -> 0 | - | `action` free text (other = read) |
| audio_file | media (audio) | 692 / 1755 / 646 | 8 -> 0 | catalogue (action: 7) | catalogue detail (size limits, WAV / AIFF without ffmpeg); tags values string or list |
| look_through_camera | media (camera) | 177 / 277 / 175 | 0 -> 0 | - | description and property texts shortened |
| listen_here | media (microphone) | 131 / 131 / 131 | 0 -> 0 | - | new 2026-11-02: the owner's microphone, always usable |
| create_diagram | media (diagrams) | 596 / 899 / 586 | 4 -> 0 | - | `formats` without enum; sequence participants / messages named in the description |
| generate_image | media (generation) | 282 / 348 / 258 | 2 -> 0 | - | description and property texts shortened |
| generate_music | media (generation) | 194 / 296 / 194 | 2 -> 0 | - | description and property texts shortened; 2026-10-16: text-to-music, uses no data (sonification is music_create sonify) |
| generate_video | media (generation) | 346 / 578 / 312 | 3 -> 0 | - | `audio` enum removed (aliases pass; run() refuses unknown modes); model named by comfyui.video_model |
| separate_audio | media (separation) | - / - / 296 | 0 -> 0 | - | new 2026-12-08 (owner: a general tool, on, licence warning): vocals + instrumental (BS-RoFormer) or 4 stems (htdemucs) through audio-separator, GPU when free else CPU; keyword-only |
| text_to_audio | media (generation) | 169 / 272 / 166 | 3 -> 0 | - | description and property texts shortened |
| transcribe_audio | media (generation) | 168 / 292 / 167 | 1 -> 0 | - | description and property texts shortened |
| convert_graphic | media (graphics) | 749 / 836 / 731 | 4 -> 0 | - | description and property texts shortened |
| create_svg | media (graphics) | 460 / 642 / 460 | 3 -> 0 | - | shape `type`, scale bounds, shapes minItems left to build_svg (refuses naming the field) |
| edit_image | media (image_edit) | 336 / 479 / 302 | 2 -> 0 | - | description and property texts shortened |
| upscale_image | media (image_edit) | 77 / 171 / 76 | 1 -> 0 | - | description and property texts shortened |
| instrument | media (instruments) | 362 / 537 / 351 | 5 -> 0 | - | `action` optional (default) |
| create_midi | media (midi) | 600 / 627 / 576 | 3 -> 0 | - | code fix: score as JSON text accepted |
| create_3d_model | media (model3d) | 630 / 802 / 626 | 3 -> 0 | - | `formats` without enum; FORMAT_ALIASES constant |
| convert_tablature | media (musician_files) | 446 / 637 / 446 | 4 -> 0 | - | description and property texts shortened |
| create_chord_sheet | media (musician_files) | 476 / 546 / 446 | 2 -> 0 | - | description and property texts shortened |
| create_daw_project | media (musician_files) | 288 / 700 / 288 | 2 -> 0 | catalogue (format: 3) | flat catalogue on `format` (reaper / lmms / hydrogen project shapes on demand) |
| create_score | media (notation) | 646 / 883 / 631 | 4 -> 0 | - | only `tracks` declared, other score keys named; layout "none" = as is (code change, the enum used to refuse it) |
| convert_photo | media (photos) | 400 / 504 / 378 | 3 -> 0 | - | description and property texts shortened |
| media_control | media (player) | 174 / 239 / 174 | 2 -> 0 | - | description and property texts shortened |
| play_media | media (player) | 231 / 444 / 227 | 4 -> 0 | - | code fix: `source` lower-cased |
| speakers | media (speakers) | 541 / 860 / 541 | 5 -> 0 | catalogue (action: 7) | catalogue detail (diarization engine, enrolment); path read only by the path actions |
| subtitles | media (subtitles) | 573 / 918 / 554 | 6 -> 0 | catalogue (action: 8) | catalogue detail; sync items typed |
| analyze_video | media (understanding) | 230 / 313 / 218 | 0 -> 0 | - | description and property texts shortened |
| summarize_document | media (understanding) | 246 / 350 / 245 | 0 -> 0 | - | code fix: `detail` lower-cased |
| add_audio_to_video | media (video) | 316 / 508 / 294 | 3 -> 0 | - | `audio` enum removed (aliases sfx / voiceover pass) |
| extend_video | media (video) | 446 / 701 / 410 | 4 -> 0 | - | as generate_video |
| resize_video | media (video_resize) | new 2026-12-15, 184 | - | keyword-only | GRK-19 a copy of a video at 480p-2160p (short side), keep / pad / crop, audio copied, never over the original; Media studio > Video > Resolution |
| analyze_image | media (vision) | 146 / 225 / 142 | 0 -> 0 | - | description and property texts shortened |
| ask_model | media (vision) | 160 / 218 / 160 | 0 -> 0 | - | description and property texts shortened |
| speak_replies | media (voice_reply) | 188 / 213 / 180 | 0 -> 0 | - | description and property texts shortened |
| list_voices | media (voices) | 49 / 63 / 49 | 0 -> 0 | - | description and property texts shortened |
| save_voice | media (voices) | 204 / 309 / 204 | 0 -> 0 | - | description and property texts shortened |
| speak_with_voice | media (voices) | 187 / 333 / 186 | 4 -> 0 | - | code fix: `format` lower-cased; no longer claims the language defaults to Italian |
| calendar_add_event | personal (calendar) | 186 / 399 / 186 | 5 -> 0 | - | description and property texts shortened |
| calendar_delete_event | personal (calendar) | 70 / 134 / 69 | 1 -> 0 | - | description and property texts shortened |
| calendar_export | personal (calendar) | 71 / 132 / 71 | 0 -> 0 | - | description and property texts shortened |
| calendar_list_events | personal (calendar) | 90 / 194 / 88 | 2 -> 0 | - | description and property texts shortened |
| contacts_find | personal (calendar) | 75 / 122 / 74 | 1 -> 0 | - | description and property texts shortened |
| contacts_save | personal (calendar) | 97 / 194 / 98 | 4 -> 0 | - | every property described; the optional fields carry no type (run() takes any value as text): within 2% of main |
| read_email | personal (email) | 112 / 222 / 110 | 1 -> 0 | - | count 1-N clamped (stated) |
| send_email | personal (email) | 153 / 285 / 149 | 1 -> 0 | - | description and property texts shortened |
| add_knowledge_source | personal (knowledge) | 76 / 163 / 76 | 1 -> 0 | - | description and property texts shortened |
| list_knowledge_sources | personal (knowledge) | 69 / 85 / 68 | 0 -> 0 | - | description and property texts shortened |
| search_documents | personal (knowledge) | 449 / 605 / 410 | 2 -> 0 | - | max_results clamped (stated) |
| read_document | personal (knowledge) | - / - / 144 | 0 -> 0 | - | FEAT-6 (2026-11-28): one document whole, `start` for the rest; new, trimmed under the ratchet |
| locate_me | personal (location) | 125 / 189 / 116 | 0 -> 0 | - | description and property texts shortened |
| forget | personal (memory) | 70 / 134 / 70 | 1 -> 0 | - | description and property texts shortened |
| recall | personal (memory) | 72 / 150 / 71 | 1 -> 0 | - | description and property texts shortened |
| remember | personal (memory) | 246 / 339 / 234 | 2 -> 0 | - | `type` optional, without enum (other: user) |
| search_conversations | personal (memory) | 182 / 219 / 178 | 1 -> 0 | - | max_results clamped (stated) |
| update_working_memory | personal (memory) | 320 / 392 / 311 | 0 -> 0 | - | empty content refused unless `section` is given (merged with main's guard) |
| recall_context | personal (recall) | 123 / 262 / 123 | 2 -> 0 | - | `id` string (17 coerced, "#17" accepted) |
| diagnose_turn | personal (diagnose) | - / - / 156 | 0 -> 0 | - | SG-3 (2026-12-18): read-only digest of a past turn of the user's own chats (another user's chat is "not found"): request, tool calls with arguments and results, findings checked by code (asked vs told, refusals fixed on retry, quality lowered / not loaded, visual check, receipts), log lines, files made, declared work files (`Tool.diagnostic_files`); keyword-only, bounded, secrets masked. EV-2: a "diagnosis" card (the cause class named by code, causation supported / uncertain) offers to pin the diagnosed turn as a lab case, only on the user's click; schema unchanged |
| cancel_scheduled_task | personal (scheduling) | 76 / 108 / 72 | 1 -> 0 | - | description and property texts shortened |
| list_scheduled_tasks | personal (scheduling) | 62 / 85 / 61 | 0 -> 0 | - | description and property texts shortened |
| schedule_task | personal (scheduling) | 530 / 1082 / 401 | 4 -> 0 | catalogue (schedule_type: 5) | `schedule` as a catalogue on schedule_type (5 shapes on demand; path_objects schedule.path kept); a missing key of the chosen type now refused by validation (run() refused it already) |
| save_skill | personal (skills) | 198 / 274 / 198 | 0 -> 0 | - | description and property texts shortened |
| search_skills | personal (skills) | 75 / 154 / 75 | 1 -> 0 | - | description and property texts shortened |
| update_todos | personal (todos) | 185 / 334 / 183 | 4 -> 0 | - | description and property texts shortened |
| add_user_action | personal (user_actions) | 292 / 361 / 291 | 1 -> 0 | - | description and property texts shortened |
| list_user_actions | personal (user_actions) | 134 / 184 / 134 | 1 -> 0 | - | description and property texts shortened |
| business_competitors | professional (competitor_tool) | 275 / 500 / 341 | 5 -> 0 | - | cell shape declared: +66 tokens (owner's approval) |
| business_calc | professional (tools) | 646 / 1791 / 1,022 | 37 -> 0 | catalogue (kind: 6) | code fix: quote stamp_duty=false honoured; model-facing schema = `kind` + the argument names (typed_brief_properties), full schemas in the catalogue (owner_ok) |
| business_content_calendar | professional (tools) | 217 / 559 / 369 | 8 -> 0 | - | channel / event shapes declared: +152 tokens (owner's approval) |
| business_crm | professional (tools) | 506 / 922 / 567 | 19 -> 0 | catalogue (action: 10) | model-facing schema = `action` + the argument names (typed_brief_properties), full schemas in the catalogue (owner_ok) |
| business_dashboard | professional (tools) | 257 / 588 / 259 | 3 -> 0 | - | as business_kpi |
| business_invoice_check | professional (tools) | 131 / 212 / 122 | 2 -> 0 | - | description and property texts shortened |
| business_kpi | professional (tools) | 249 / 565 / 246 | 2 -> 0 | - | `columns` keys checked by propertyNames (unknown field refused) |
| business_plan | professional (tools) | 242 / 1316 / 596 | 1 -> 0 | - | plan shape declared (shapeless on main): +354 tokens (owner's approval) |
| business_statistics | professional (tools) | 194 / 319 / 196 | 3 -> 0 | - | description and property texts shortened |
| fin_budget | professional (tools) | 317 / 780 / 315 | 7 -> 0 | catalogue (action: 5) | columns / rules / date filters in the catalogue |
| fin_invest | professional (tools) | 238 / 326 / 241 | 2 -> 0 | catalogue (action: 6) | description and property texts shortened |
| fin_ledger | professional (tools) | 113 / 217 / 112 | 2 -> 0 | - | description and property texts shortened |
| fin_loan | professional (tools) | 223 / 338 / 223 | 2 -> 0 | catalogue (action: 4) | description and property texts shortened |
| fin_rates | professional (tools) | 191 / 341 / 229 | 4 -> 0 | catalogue (action: 2) | model-facing schema = `action` + the argument names (typed_brief_properties) (owner_ok) |
| fin_tax | professional (tools) | 310 / 398 / 297 | 2 -> 0 | catalogue (action: 6) | description and property texts shortened |
| legal_contract_review | professional (tools) | 245 / 331 / 245 | 1 -> 0 | - | description and property texts shortened |
| legal_deadline | professional (tools) | 410 / 569 / 406 | 3 -> 0 | - | description and property texts shortened |
| legal_employment | professional (tools) | 345 / 788 / 507 | 10 -> 0 | catalogue (action: 2) | model-facing schema = `action` + the argument names (typed_brief_properties) (owner_ok) |
| legal_letter | professional (tools) | 320 / 843 / 325 | 3 -> 0 | catalogue (kind: 6) | flat catalogue on `kind` (21 field descriptions on demand; unknown fields refused) |
| legal_source | professional (tools) | 423 / 652 / 425 | 4 -> 0 | catalogue (source: 3) | model-facing schema = `source` + the argument names (typed_brief_properties); within 2% of main |
