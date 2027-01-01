"use strict";

// A kanban board. Columns in order; the first is the backlog, the last is "done". A column may have a WIP limit
// (cards it can hold at once; the first and last column never have one). Moving a card into the second column
// starts it, into the last column finishes it; the cycle time is from start to done in whole hours, rounded down.

const { Card } = require("./card");

class BoardError extends Error {}
class WipLimitReached extends BoardError {}

const HOUR_MS = 60 * 60 * 1000;

class Board {
  constructor(columns, clock = () => new Date()) {
    if (columns.length < 3) throw new BoardError("a board needs at least three columns");
    this.columns = columns.map((c) => ({ name: c.name, limit: c.limit ?? null }));
    this.columns[0].limit = null;
    this.columns[this.columns.length - 1].limit = null;
    this.clock = clock;
    this.cards = new Map();
    this.nextId = 1;
  }

  column(name) {
    const found = this.columns.find((c) => c.name === name);
    if (!found) throw new BoardError(`no column ${name}`);
    return found;
  }

  card(id) {
    const found = this.cards.get(id);
    if (!found) throw new BoardError(`no card ${id}`);
    return found;
  }

  cardsIn(name) {
    this.column(name);
    return [...this.cards.values()].filter((card) => card.column === name);
  }

  add(title) {
    const card = new Card(`T-${this.nextId}`, title, this.columns[0].name, this.clock());
    this.nextId += 1;
    this.cards.set(card.id, card);
    return card;
  }

  move(id, to) {
    const card = this.card(id);
    const target = this.column(to);
    if (card.column === to) throw new BoardError(`${id} is already in ${to}`);
    if (card.blocked) throw new BoardError(`${id} is blocked: ${card.blockedReason}`);
    if (target.limit !== null && this.cardsIn(to).length >= target.limit) {
      throw new WipLimitReached(`${to} holds at most ${target.limit} cards`);
    }
    const now = this.clock();
    const index = this.columns.indexOf(target);
    if (index === 1 && card.startedAt === null) card.startedAt = now;
    card.doneAt = index === this.columns.length - 1 ? now : null;
    card.moves.push({ from: card.column, to, at: now });
    card.column = to;
    return card;
  }

  block(id, reason) {
    if (!reason) throw new BoardError("say why the card is blocked");
    this.card(id).blockedReason = reason;
  }

  unblock(id) {
    this.card(id).blockedReason = null;
  }

  cycleHours(id) {
    const card = this.card(id);
    if (card.doneAt === null || card.startedAt === null) return null;
    return Math.floor((card.doneAt - card.startedAt) / HOUR_MS);
  }

  summary() {
    return this.columns.map((c) => ({ column: c.name, cards: this.cardsIn(c.name).length, limit: c.limit }));
  }
}

module.exports = { Board, BoardError, WipLimitReached };
