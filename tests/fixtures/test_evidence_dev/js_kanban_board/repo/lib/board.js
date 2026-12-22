'use strict';

// A small kanban board with work-in-progress (WIP) limits per column.
// Cards move one column at a time, forwards or backwards, except that a card
// in the last column ("done") never moves again.

const DEFAULT_COLUMNS = ['todo', 'doing', 'review', 'done'];
const DEFAULT_WIP_LIMITS = { doing: 3, review: 2 };
const MAX_POINTS = 13;

class BoardError extends Error {
  constructor(message) {
    super(message);
    this.name = 'BoardError';
  }
}

class Card {
  constructor(title, points = 1) {
    if (typeof title !== 'string' || title.trim() === '') {
      throw new TypeError('a card needs a title');
    }
    if (!Number.isInteger(points) || points < 0 || points > MAX_POINTS) {
      throw new RangeError(`points must be an integer from 0 to ${MAX_POINTS}`);
    }
    this.title = title.trim();
    this.points = points;
    this.id = null;
  }
}

class Board {
  constructor({ columns = DEFAULT_COLUMNS, wipLimits = DEFAULT_WIP_LIMITS } = {}) {
    if (columns.length < 2) {
      throw new BoardError('a board needs at least two columns');
    }
    this.columns = [...columns];
    this.wipLimits = { ...wipLimits };
    this._cards = new Map(columns.map((name) => [name, []]));
    this._nextId = 1;
  }

  _list(column) {
    const list = this._cards.get(column);
    if (!list) throw new BoardError(`unknown column: ${column}`);
    return list;
  }

  canAdd(column) {
    const limit = this.wipLimits[column];
    return limit === undefined || this._list(column).length < limit;
  }

  _checkLimit(column) {
    const limit = this.wipLimits[column];
    if (limit !== undefined && this._list(column).length >= limit) {
      throw new BoardError(`WIP limit of ${limit} reached in ${column}`);
    }
  }

  add(card, column = this.columns[0]) {
    if (!(card instanceof Card)) throw new TypeError('only Card objects can be added');
    if (card.id !== null) throw new BoardError('card is already on a board');
    this._checkLimit(column);
    card.id = this._nextId;
    this._nextId += 1;
    this._list(column).push(card);
    return card.id;
  }

  find(cardId) {
    for (const [column, list] of this._cards) {
      const index = list.findIndex((card) => card.id === cardId);
      if (index !== -1) return { column, index, card: list[index] };
    }
    return null;
  }

  move(cardId, to) {
    const found = this.find(cardId);
    if (!found) throw new BoardError(`no card ${cardId}`);
    if (found.column === to) return found.card;
    const lastColumn = this.columns[this.columns.length - 1];
    if (found.column === lastColumn) {
      throw new BoardError('finished cards cannot move');
    }
    const fromIdx = this.columns.indexOf(found.column);
    const toIdx = this.columns.indexOf(to);
    if (toIdx === -1) throw new BoardError(`unknown column: ${to}`);
    if (Math.abs(toIdx - fromIdx) > 1) {
      throw new BoardError('cards move one column at a time');
    }
    this._checkLimit(to);
    this._list(found.column).splice(found.index, 1);
    this._list(to).push(found.card);
    return found.card;
  }

  remove(cardId) {
    const found = this.find(cardId);
    if (!found) throw new BoardError(`no card ${cardId}`);
    this._list(found.column).splice(found.index, 1);
    return found.card;
  }

  titles(column) {
    return this._list(column).map((card) => card.title);
  }

  points(column) {
    return this._list(column).reduce((sum, card) => sum + card.points, 0);
  }
}

module.exports = { Board, Card, BoardError, DEFAULT_COLUMNS, MAX_POINTS };
