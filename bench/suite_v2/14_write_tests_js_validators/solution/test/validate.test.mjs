import { test } from "node:test";
import assert from "node:assert/strict";
import { validateAge, validateEmail, validatePassword, validateSignup } from "../src/validate.js";

test("email", () => {
  assert.deepEqual(validateEmail("anna@example.com"), []);
  assert.deepEqual(validateEmail(""), ["email is required"]);
  assert.deepEqual(validateEmail(undefined), ["email is required"]);
  assert.deepEqual(validateEmail("anna@example"), ["email is not valid"]);
  assert.deepEqual(validateEmail("anna@example.c"), ["email is not valid"]);
  assert.deepEqual(validateEmail("an na@example.com"), ["email is not valid"]);
  assert.deepEqual(validateEmail("a".repeat(250) + "@x.it"), ["email is too long"]);
  assert.deepEqual(validateEmail("a".repeat(248) + "@x.it"), []);
});

test("password", () => {
  assert.deepEqual(validatePassword("Abcdefg1"), []);
  assert.deepEqual(validatePassword(""), ["password is required"]);
  assert.deepEqual(validatePassword("Abcdef1"), ["password must be at least 8 characters"]);
  assert.deepEqual(validatePassword("abcdefg1"), ["password needs an uppercase letter"]);
  assert.deepEqual(validatePassword("Abcdefgh"), ["password needs a digit"]);
  assert.deepEqual(validatePassword("Abcd efg1"), ["password cannot contain spaces"]);
  assert.deepEqual(validatePassword("Abc1", { minLength: 4 }), []);
});

test("age", () => {
  assert.deepEqual(validateAge(18), []);
  assert.deepEqual(validateAge(120), []);
  assert.deepEqual(validateAge(17), ["you must be at least 18"]);
  assert.deepEqual(validateAge(121), ["age is not realistic"]);
  assert.deepEqual(validateAge(30.5), ["age must be a whole number"]);
  assert.deepEqual(validateAge("30"), ["age must be a whole number"]);
});

test("signup", () => {
  assert.deepEqual(validateSignup({ email: "anna@example.com", password: "Secret123", age: 30 }), { valid: true, errors: {} });
  const bad = validateSignup({ email: "anna@example.com", password: "xAnna1234", age: 30 });
  assert.equal(bad.valid, false);
  assert.deepEqual(bad.errors, { password: ["password cannot contain the email name"] });
  const many = validateSignup({ email: "x", password: "short", age: 10 });
  assert.equal(many.valid, false);
  assert.deepEqual(Object.keys(many.errors).sort(), ["age", "email", "password"]);
});
