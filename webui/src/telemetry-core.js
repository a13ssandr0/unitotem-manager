// The usage-statistics choice: wording and decisions without DOM, tested by node --test (tests/telemetry-core.test.mjs).
// `status` is the message of Settings/Telemetry/status: {choice: true | false | null, configured: boolean}.

export const NOTICE = 'Help improve UniTotem by sending anonymous data once a week: version, hardware type and error codes. ' +
  'No content, no identifiers.'

// The question is asked of an administrator while nobody has answered. No other state asks it.
export function needsChoice(status, user) {
  return Boolean(status) && status.choice === null && Boolean(user?.perms?.includes('admin'))
}

// What the Settings row says about the state
export function choiceLabel(status) {
  if (!status || status.choice === null) return 'Not chosen'
  return status.choice ? 'Sharing' : 'Not sharing'
}

// The exact report as a person reads it: the server's text, indented. null when the text is not JSON.
export function prettyPayload(text) {
  if (typeof text !== 'string') return null
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return null
  }
}
