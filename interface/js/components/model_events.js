/** What the Model pill (model_pill.js), the memory clock (memory_clock.js) and a model's choice (model_prepare.js) tell
 * each other. */
export const MODEL_MEMORY_EVENT = "carlegid:model-memory";     // memory clock -> pill: {loaded}
export const MODEL_POWER_EVENT = "carlegid:model-power";       // pill, choice -> memory clock: a load / unload happened
export const MODEL_PREPARE_EVENT = "carlegid:model-prepare";   // choice -> pill: {active, model}, the chosen model loads
