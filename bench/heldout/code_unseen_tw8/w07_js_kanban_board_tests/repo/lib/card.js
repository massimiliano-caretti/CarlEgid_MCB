"use strict";

class Card {
  constructor(id, title, column, now) {
    if (!title || !title.trim()) throw new TypeError("a card needs a title");
    this.id = id;
    this.title = title.trim();
    this.column = column;
    this.createdAt = now;
    this.startedAt = null;
    this.doneAt = null;
    this.blockedReason = null;
    this.moves = [];
  }

  get blocked() {
    return this.blockedReason !== null;
  }
}

module.exports = { Card };
