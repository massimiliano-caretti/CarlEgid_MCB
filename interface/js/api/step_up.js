// @ts-check
/**
 * SR26-06: a sensitive change made from an account signed in from the network (accounts and roles, API keys,
 * connector credentials, the full backup) answers 403 with the X-CarlEgid-Step-Up header when the sign-in is older than
 * 10 minutes (engine/api/dependencies.py recent_sign_in). The interface then asks for the password again in its own
 * dialog (components/step_up_dialog.js, loaded only then) and EngineClient.request sends the same request once more.
 * Nothing in the chat goes through this: only the settings' routes ask for it, and the chat bar is never touched.
 */

/**
 * True when the engine asked for a recent sign-in and the user then confirmed the password: the request is repeated.
 * @param {Response} response @param {any} client the EngineClient that made the request
 */
export async function stepUpConfirmed(response, client) {
  if (response.status !== 403 || !response.headers.get("x-carlegid-step-up")) return false;
  try {
    const { askStepUp } = await import("../components/step_up_dialog.js");
    return await askStepUp(client);
  } catch (_) {
    return false;                                   // no dialog here (a page without it): the error is shown as before
  }
}
