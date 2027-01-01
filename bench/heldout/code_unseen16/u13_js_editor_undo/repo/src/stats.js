export function wordCount(text) {
  const words = text.trim().split(/\s+/).filter(Boolean);
  return words.length;
}

export function lineCount(text) {
  return text === "" ? 0 : text.split("\n").length;
}
