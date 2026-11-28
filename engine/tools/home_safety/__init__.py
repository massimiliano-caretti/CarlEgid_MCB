"""
The home-safety tools (TODO_LIST HS10; engine/assistant/home_safety), one per file, in the canonical tool model:

    home_safety_status        the state: on / off, armed, the senses, the alert paths, the last decisions
    home_safety_arm           arms the watch (the owner confirms)
    home_safety_disarm        disarms it (the owner confirms)
    home_safety_events        the logged decisions (labels only), newest first
    home_safety_test_alert    exercises the alert path: today the stub, nothing leaves the computer

Registered only with home_safety.enabled on (register.py, called when the chat runner starts): off, the registry,
the tool selection and the prompts stay exactly as before. Keyword-only (offered when the request names home
safety), owner only (refused in network users' turns, and in any turn of an account that is not the owner's).
Schemas and annotations: schemas.py; shared helpers: common.py. Not a medical or certified safety device; never an
emergency call.
"""
