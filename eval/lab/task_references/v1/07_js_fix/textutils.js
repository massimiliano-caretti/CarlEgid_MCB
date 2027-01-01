// Utilita' per il testo

export function capitalizeWords(text) {
  return text.split(" ").map((word) => (word ? word[0].toUpperCase() + word.slice(1) : word)).join(" ");
}

export function countWords(text) {
  return text.trim().split(/\s+/).filter(Boolean).length;
}
