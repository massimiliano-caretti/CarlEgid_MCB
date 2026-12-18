"""
Away mode (SG-9): "I'm away, go on". The agent keeps doing everything it can on its own; the questions it would ask
and the permissions nobody can give are collected for the user's return, in one batch with the recommended choices.
Risky actions wait; nothing is decided for the user.

  away_words.py   the multilingual phrases (data)
  phrases.py      says_away(text): the detector
  desk.py         the state per chat and what is held, kept in data/away/away.json; the return card's settlement
  turn.py         the chat turn's hooks: enter / leave, the step notes, ask_user held, the loop's message, the notice

The permission manager's side is engine/security/permissions/away_hold.py; the routes engine/api/routes/chat/away.py;
the interface interface/js/components/away_banner.js and away_card.js.
"""
