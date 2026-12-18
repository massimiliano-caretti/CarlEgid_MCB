"""
Settings of a PROGRAM request (2026-11-25): a message asking for something made by writing a program, in any chat
(engine/coding/turn/program_request.py), and the visual check of the images a turn's scripts make. A base class of
AgentSettings (agent.py), read as `settings.agent.<name>`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ProgramRequestSettings:
    # program_request_thinking (a repair, on): a program request outside coding mode gets the coding thinking policy,
    # adaptive (engine/agents/loop/adaptive_thinking.py); models without thinking unchanged. False = the turn setting
    program_request_thinking: bool = True
    # program_request_min_effort (owner 2026-11-25, a repair, on): an AUTOMATIC fast effort of a program request or of
    # a follow-up of its task becomes normal (fast: no thinking, 8 steps, the fast model); an effort the user chose
    # stays. False = the estimate as it is
    program_request_min_effort: bool = True
    # program_turn_seconds (owner 2026-11-25, a repair): the time budget of a program turn of a chat (write, run, look,
    # fix), in place of agent.chat_turn_seconds when longer (engine/agents/loop/chat_budget.py); 0 = chat_turn_seconds
    program_turn_seconds: int = 900
    # program_context_one_system (off until its A/B; owner 2026-11-26 accepted the proposal): a program turn's messages
    # with one leading system message, the turn's context and the other later system messages as user-side
    # "[System note]". Read by nothing since the module that applied it was removed (2026-12); kept so older
    # settings files still load. False = note_apart's shape, as before
    program_context_one_system: bool = False
    # program_request_follow_ups (a repair, on): a short follow-up of a program request ("eseguilo e fammi vedere",
    # "mostrami il file png creato"), a chain of at most program_request_follow_up_turns messages back to it, is a
    # program turn too (engine/coding/turn/program_task.py). False = only the request itself
    program_request_follow_ups: bool = True
    program_request_follow_up_turns: int = 3
    # program_request_run_push (a repair, on): a program turn that asks for a result and ran no script gets one
    # rewrite asking to write and run it (engine/agents/loop/program_run.py). False = the answer as it is
    program_request_run_push: bool = True
    # picture_program_hint (off until an A/B): one craft line in the turn note of a program turn that paints a
    # picture (program_task.PICTURE_HINT: back to front, sky gradient, light, shading, details). False = no line
    picture_program_hint: bool = False
    # Fix 3 of the quality-gap study (docs/research/2026-11-25-quality-gap-vs-unsloth-studio.md; all OFF until the
    # owner's A/B; engine/agents/prompts/program_steering.py), a program turn only: soft_image_guide = no "images"
    # pack and a turn-note line that the picture is drawn by running code; no_concise = a turn-note line that "Be
    # concise" does not apply; small_toolset = run_python, python_session, show_to_user, analyze_image, read_file,
    # write_file, list_directory and find_tools instead of the selected set
    program_request_soft_image_guide: bool = False
    program_request_no_concise: bool = False
    program_request_small_toolset: bool = False
    # program_request_compact_context (off until the owner's A/B): the history of a program request in a chat without
    # a code folder is only its last program_request_compact_turns exchanges, at most program_request_compact_tokens
    # (engine/agents/runs/compact_history.py); the chat's own window is untouched. False = the whole window as before
    program_request_compact_context: bool = False
    program_request_compact_turns: int = 3
    program_request_compact_tokens: int = 6000
    # program_request_free_content (a repair, on): the plain-talk length rule, its trim and the echo guard leave a
    # program request's code and account alone (engine/assistant/style/program_content.py). False = as before
    program_request_free_content: bool = True
    # visual_check (owner 2026-11-25: on): a picture a turn makes (coding turns: when the task asks for one) is
    # looked at by a vision model with a rubric (score 1-5); below visual_check_min_score ONE
    # repair round; the better of the two is presented, nothing deleted (engine/agents/loop/visual_check.py).
    # Each look: at most visual_check_timeout_s and visual_check_max_tokens, the image at most visual_check_image_side
    # pixels a side. False = no look
    visual_check: bool = True
    visual_check_min_score: int = 4
    visual_check_timeout_s: float = 90.0
    visual_check_max_tokens: int = 260
    visual_check_image_side: int = 1024
    # Look before describing (the owner 2026-11-25, "controlla sempre prima"; repairs, on): every picture, video, page
    # and document a turn makes (the tools' visual_output: loop/visual_kinds.py) is looked at, at most
    # visual_check_max_looks a turn;
    # visual_check_ground_truth: what each look saw (or that it could not look) goes to the model as a step note;
    # visual_claims_check: a final answer telling what no look saw is withdrawn once (visual_claims.py);
    # made_files_note: files a script made that are not pictures are told only once read (made_files.py);
    # analyze_image_scene_mode: analyze_image on a picture made in the chat describes the scene, not text first
    visual_check_max_looks: int = 4
    visual_check_ground_truth: bool = True
    visual_claims_check: bool = True
    made_files_note: bool = True
    analyze_image_scene_mode: bool = True
