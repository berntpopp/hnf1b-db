// src/api/refreshErrors.js — what a failed POST /auth/refresh means

/**
 * Another tab rotated the shared refresh cookie a moment ago. The session is
 * alive and the cookie jar already holds, or is about to hold, the new cookie.
 */
export function isRefreshRace(error) {
  const data = error?.response?.data;
  const code = data?.detail?.code ?? data?.error_code ?? data?.code;
  return error?.response?.status === 401 && code === 'refresh_race';
}

/**
 * True only when the server rejected the session. A timeout or a 5xx (for
 * example during a deploy) says nothing about it, so the user stays signed in.
 */
export function isSessionRejected(error) {
  return [401, 403].includes(error?.response?.status) && !isRefreshRace(error);
}
