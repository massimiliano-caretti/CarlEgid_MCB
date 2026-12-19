// @ts-check
/**
 * The edit form of a script graph's pause (graph_pause_card.js): each editable key's JSON Schema, as the SDK sends it
 * (carlegid_sdk/graph_state.py json_schema), checked here exactly as the SDK checks the edit when the graph resumes
 * (_value_problems): a whole number is never a boolean, a number is finite, a Literal matches value and kind, an
 * object of a TypedDict has its required keys and no other, a union accepts what any of its members accepts. The
 * graph checks again; this only spares the person an approval the graph would refuse.
 *
 * A key without a schema (an older SDK) is given the kind of its current value.
 */

import { t } from "../i18n/index.js";

/** @typedef {{ type?: string, enum?: any[], anyOf?: Schema[], items?: Schema, properties?: Record<string, Schema>,
 *   required?: string[], additionalProperties?: boolean | Schema }} Schema */

// ---------------------------------------------------------------------------
// What a schema accepts, in words
// ---------------------------------------------------------------------------

/** @param {Schema} schema @returns {string} */
export function describeSchema(schema) {
  if (!schema || typeof schema !== "object") return t("any JSON value");
  if (Array.isArray(schema.enum)) return t("one of {values}", { values: schema.enum.map((value) => JSON.stringify(value)).join(", ") });
  if (Array.isArray(schema.anyOf)) return schema.anyOf.map(describeSchema).join(" | ");
  const words = /** @type {Record<string, string>} */ ({
    string: t("text"), integer: t("a whole number"), number: t("a number"), boolean: t("true or false"),
    null: t("null"), array: t("a list"), object: t("an object"),
  });
  return (schema.type && words[schema.type]) || t("any JSON value");
}

/** A schema for a key the script described none of: the kind of its current value (null: anything). */
export function schemaOfValue(/** @type {any} */ value) {
  if (typeof value === "string") return { type: "string" };
  if (typeof value === "boolean") return { type: "boolean" };
  if (typeof value === "number") return { type: "number" };
  return {};
}

// ---------------------------------------------------------------------------
// Checking a value (carlegid_sdk/graph_state.py _value_problems)
// ---------------------------------------------------------------------------

const isObject = (/** @type {any} */ value) => value !== null && typeof value === "object" && !Array.isArray(value);

/**
 * Why the value does not match the schema ([] = it does), each reason with its path ("plan.steps[2]: expected text").
 * @param {any} value @param {Schema} schema @param {string} where @returns {string[]}
 */
export function schemaProblems(value, schema, where) {
  const expected = () => [t("{field}: expected {type}", { field: where, type: describeSchema(schema) })];
  if (!schema || typeof schema !== "object" || !Object.keys(schema).length) return [];
  if (Array.isArray(schema.enum)) {
    return schema.enum.some((option) => option === value && typeof option === typeof value) ? [] : expected();
  }
  if (Array.isArray(schema.anyOf)) {
    return schema.anyOf.some((member) => !schemaProblems(value, member, where).length) ? [] : expected();
  }
  switch (schema.type) {
    case "null": return value === null ? [] : expected();
    case "boolean": return typeof value === "boolean" ? [] : expected();
    case "integer": return Number.isInteger(value) ? [] : expected();
    case "number": return typeof value === "number" && Number.isFinite(value) ? [] : expected();
    case "string": return typeof value === "string" ? [] : expected();
    case "array": {
      if (!Array.isArray(value)) return expected();
      const items = schema.items || {};
      return value.flatMap((item, index) => schemaProblems(item, items, `${where}[${index}]`));
    }
    case "object": return objectProblems(value, schema, where, expected);
    default: return [];
  }
}

/** @param {any} value @param {Schema} schema @param {string} where @param {() => string[]} expected */
function objectProblems(value, schema, where, expected) {
  if (!isObject(value)) return expected();
  const properties = schema.properties;
  if (!properties) {
    const inner = isObject(schema.additionalProperties) ? /** @type {Schema} */ (schema.additionalProperties) : {};
    return Object.entries(value).flatMap(([key, item]) => schemaProblems(item, inner, `${where}.${key}`));
  }
  const problems = Object.keys(value).filter((key) => !Object.hasOwn(properties, key))
    .map((key) => t("{field}: not a key of this object", { field: `${where}.${key}` }));
  for (const key of schema.required || []) {
    if (!Object.hasOwn(value, key)) problems.push(t("{field}: required", { field: `${where}.${key}` }));
  }
  for (const [key, item] of Object.entries(value)) {
    if (Object.hasOwn(properties, key)) problems.push(...schemaProblems(item, properties[key], `${where}.${key}`));
  }
  return problems;
}

// ---------------------------------------------------------------------------
// The field that edits a key
// ---------------------------------------------------------------------------

/**
 * The input a key gets: text, whole number, number, yes / no, a choice, or JSON for everything else.
 * @param {Schema} schema @returns {"string" | "integer" | "number" | "boolean" | "enum" | "json"}
 */
export function fieldKind(schema) {
  if (Array.isArray(schema?.enum) && schema.enum.length) return "enum";
  if (schema?.type === "string" || schema?.type === "integer" || schema?.type === "number" || schema?.type === "boolean") {
    return schema.type;
  }
  return "json";
}

/**
 * The value a field's raw text stands for: {value} or {problem} (a number that is none, JSON that does not parse).
 * @param {string} kind @param {string} raw @param {string} where
 * @returns {{ value?: any, problem?: string }}
 */
export function readField(kind, raw, where) {
  if (kind === "string") return { value: raw };
  if (kind === "integer" || kind === "number") {
    const number = raw.trim() === "" ? NaN : Number(raw);
    return Number.isFinite(number) ? { value: number } : { problem: t("{field}: expected {type}", {
      field: where, type: describeSchema({ type: kind }) }) };
  }
  try {
    return { value: JSON.parse(raw) };
  } catch (_) {
    return { problem: t("{field}: not valid JSON", { field: where }) };
  }
}
