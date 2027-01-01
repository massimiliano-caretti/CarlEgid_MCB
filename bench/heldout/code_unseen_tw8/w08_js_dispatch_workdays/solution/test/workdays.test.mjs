import { test } from "node:test";
import assert from "node:assert/strict";
import {
  addWorkingDays, deliveryDay, isWorkingDay, nextWorkingDay, parseDay, shipDay, workingDaysBetween,
} from "../src/workdays.js";

// 2026-09-14 is a Monday
const HOLIDAYS = new Set(["2026-09-16"]);

test("days are parsed strictly", () => {
  assert.equal(parseDay("2026-09-14").getTime(), Date.UTC(2026, 8, 14));
  for (const bad of ["2026-02-30", "2026-13-01", "2026-9-14", "14/09/2026", ""]) {
    assert.throws(() => parseDay(bad), RangeError);
  }
});

test("working days, weekends and holidays", () => {
  assert.equal(isWorkingDay("2026-09-14"), true);
  assert.equal(isWorkingDay("2026-09-19"), false);                       // Saturday
  assert.equal(isWorkingDay("2026-09-20"), false);                       // Sunday
  assert.equal(isWorkingDay("2026-09-16", HOLIDAYS), false);
  assert.equal(nextWorkingDay("2026-09-19"), "2026-09-21");
  assert.equal(nextWorkingDay("2026-09-16", HOLIDAYS), "2026-09-17");
  assert.equal(nextWorkingDay("2026-09-15", HOLIDAYS), "2026-09-15");
});

test("adding working days, forwards and backwards", () => {
  assert.equal(addWorkingDays("2026-09-18", 1), "2026-09-21");
  assert.equal(addWorkingDays("2026-09-14", 3, HOLIDAYS), "2026-09-18");
  assert.equal(addWorkingDays("2026-09-21", -1), "2026-09-18");
  assert.equal(addWorkingDays("2026-09-14", 0), "2026-09-14");
  assert.throws(() => addWorkingDays("2026-09-14", 1.5), TypeError);
});

test("working days between two days", () => {
  assert.equal(workingDaysBetween("2026-09-14", "2026-09-18"), 4);
  assert.equal(workingDaysBetween("2026-09-14", "2026-09-18", HOLIDAYS), 3);
  assert.equal(workingDaysBetween("2026-09-18", "2026-09-21"), 1);
  assert.equal(workingDaysBetween("2026-09-18", "2026-09-14"), -4);
  assert.equal(workingDaysBetween("2026-09-14", "2026-09-14"), 0);
});

test("ship day and cut-off", () => {
  assert.equal(shipDay("2026-09-14T14:59:00Z"), "2026-09-14");
  assert.equal(shipDay("2026-09-14T15:00:00Z"), "2026-09-15");
  assert.equal(shipDay("2026-09-15T16:30:00Z", HOLIDAYS), "2026-09-17");
  assert.equal(shipDay("2026-09-19T10:00:00Z"), "2026-09-21");
  assert.equal(shipDay("2026-09-18T15:00:00Z"), "2026-09-21");
  assert.throws(() => shipDay("yesterday"), RangeError);
});

test("delivery day", () => {
  assert.equal(deliveryDay("2026-09-19T10:00:00Z", 2), "2026-09-23");
  assert.equal(deliveryDay("2026-09-14T09:00:00Z", 2, HOLIDAYS), "2026-09-17");
});
