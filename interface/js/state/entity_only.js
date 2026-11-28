/**
 * The Entity, not persons (CLAUDE.md: in CarlEgid there are no persons, only the Entity named CarlEgid). The
 * interface's persona choices are switched off here first, as the trimming rule asks (switch off, measure, then
 * delete): the "Personality" of the Modes panel and the persona section of Settings (the chat always sends no
 * persona, the voice and the avatar are CarlEgid's own), the question of how CarlEgid speaks of itself (first start,
 * welcome guide, Settings) and the "First.Last:" speaker line above the messages. UI audit of 27/11, step 4; the code
 * behind them goes once the owner confirms. The account's own gender (the user's, for the words that agree with
 * them) is not a persona and stays.
 */
export const ENTITY_ONLY = true;
