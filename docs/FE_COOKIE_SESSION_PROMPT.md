# Frontend prompt: Cookie-based session management

Paste everything below the line into your frontend AI assistant / hand it to the FE developer.

---

You are working on the Ops Pilot Next.js frontend (TypeScript). The backend (`/api/v1`) has moved from "bearer token kept
by the client" to **HttpOnly cookie sessions** with a rotating refresh token and CSRF protection. Update the auth layer so
the app uses cookies. Reuse the existing fetch helper / auth context; do not add a new HTTP or auth library.
All JSON is camelCase.

## 0. How the backend session works (read first)
`POST /auth/login` sets three cookies on the **API host**:

| Cookie          | JS-readable | Lifetime  | Purpose                                                    |
|-----------------|-------------|-----------|------------------------------------------------------------|
| `access_token`  | no          | 15 min    | JWT, sent automatically; authenticates every request       |
| `refresh_token` | no          | 7 days    | opaque, only sent to `/api/v1/auth/*`, **rotates on use**  |
| `csrf_token`    | yes         | 7 days    | must be echoed in the `X-CSRF-Token` header on writes      |

The login / refresh / change-password response body is:
```ts
interface TokenOut {
  accessToken: string;   // IGNORE in the browser. Never store it.
  tokenType: "bearer";
  expiresIn: number;     // seconds (access token lifetime)
  csrfToken: string | null;
  user: CurrentUser;     // same shape as GET /me
}
```
Authentication rules the FE must respect:
- Cookie-authenticated **POST / PUT / PATCH / DELETE** need header `X-CSRF-Token: <csrfToken>`. GET/HEAD/OPTIONS do not.
  Missing or wrong -> `403 { error: { code: "csrf_failed" } }`.
- `POST /auth/refresh` is the one exception: it needs the refresh cookie and the fixed header
  `X-Requested-With: XMLHttpRequest`. **No CSRF token is needed**, so it works right after a page reload. No body.
  Missing header or a disallowed `Origin` -> `403 csrf_failed`. Its response returns a fresh `csrfToken`.

## 1. Send cookies on every API request
- `fetch(url, { credentials: "include", ... })` (axios: `withCredentials: true`) in the one shared request helper.
- Remove every `Authorization: Bearer` header, and remove all reads/writes of the access token in
  `localStorage` / `sessionStorage` / non-HttpOnly cookies / state persisted to disk.
- The frontend origin must be in the backend `CORS_ORIGINS` exactly (no wildcard). If requests fail with a CORS error
  only in the browser, that is the first thing to check.

## 2. Keep the CSRF token
- Store `csrfToken` from every login / refresh / change-password response in **memory** (auth store or context).
  Always overwrite it with the newest one; each of those calls issues a fresh value.
- The request helper adds `X-CSRF-Token: <csrfToken>` automatically to POST/PUT/PATCH/DELETE (including `/auth/logout`
  and `/auth/change-password`). Do not add it to GET. `/auth/refresh` uses `X-Requested-With` instead (section 3).
- Always use the response-body value. Do not read the `csrf_token` cookie: with a separate host (for example
  `app.example.com` and `api.example.com`) `document.cookie` cannot see the API host's cookie, and you do not need to.

## 3. Session flow
**Login** `POST /auth/login { username, password }` -> store `user` + `csrfToken`; route to the app
(or to the change-password screen if `user.mustChangePassword`).

**Restore on page load / hard refresh** (memory is empty after a reload, the cookies are not):
1. Call `POST /auth/refresh` with header `X-Requested-With: XMLHttpRequest` (no CSRF token needed).
2. 200 -> store `user` + `csrfToken`, render the app. 401 -> render the login page.
3. Show a full-page loading state until this resolves; do not flash the login screen.

**Silent refresh on 401** in the shared request helper:
1. A response with status 401 and `error.code` of `invalid_token` or `unauthorized` -> call `POST /auth/refresh` **once**,
   (header `X-Requested-With: XMLHttpRequest`), then replay the original request with the new CSRF token.
2. Share a single in-flight refresh promise so parallel 401s trigger exactly one refresh (the refresh token rotates; two
   simultaneous refreshes are the only thing that can log the user out by accident).
3. If the refresh itself returns 401, clear auth state and redirect to login (keep the return URL).
4. Never retry `/auth/login` or `/auth/refresh` on 401, and never loop: one replay per request.
5. Optional: schedule a proactive refresh about 60 seconds before `expiresIn` elapses.

**Logout** `POST /auth/logout` (CSRF header) -> then clear in-memory user/csrf state, clear any cached queries, go to login.
Do this even if the call fails.

**Change password** `POST /auth/change-password { currentPassword, newPassword }` returns a new session in the same
`TokenOut` shape. **Replace the stored `csrfToken` and `user` with the response values.** All other devices are signed out.

## 4. Error handling to add / keep
- 401 `invalid_credentials` (login) -> inline form error. 429 `too_many_attempts` -> show the message (lockout).
- 401 `invalid_token` / `unauthorized` -> the refresh flow above.
- 403 `csrf_failed` on a write -> the stored token is stale: run the refresh flow once, then replay; if it fails again, go to login.
- 403 `csrf_failed` on `/auth/refresh` -> the `X-Requested-With` header is missing or the app origin is not in the backend
  `CORS_ORIGINS`; this is a bug/config issue, do not retry in a loop.
- 403 `account_disabled` -> sign the user out and show "This account is disabled".
- 403 `password_change_required` -> route to change-password.
- 403 `forbidden` -> unchanged ("no access").

## 5. Local development
- Cookies are not `Secure` when the backend runs with `ENV=development`, so plain `http://localhost` works.
- `localhost:3000` -> `localhost:8000` counts as the **same site**, so `SameSite=Lax` cookies are sent on fetches with
  `credentials: "include"`. A non-localhost custom domain for only one side would not be.
- Next.js: do auth in client components / the shared client helper. If you use server components or middleware to read the
  session, forward the incoming `Cookie` header to the API; do not re-store tokens.

## 6. Acceptance checklist
- [ ] No access token appears in `localStorage`, `sessionStorage`, JS-readable cookies, URLs, or logs.
- [ ] Login, reload the page, and you stay signed in (refresh on load).
- [ ] Wait out the access token (or set `JWT_EXPIRE_MINUTES=1` locally): the next request transparently refreshes and succeeds.
- [ ] Five parallel requests with an expired access token cause exactly one `/auth/refresh` call.
- [ ] Every POST/PUT/PATCH/DELETE (except `/auth/refresh`) carries `X-CSRF-Token`; removing it in devtools yields `csrf_failed`.
- [ ] `/auth/refresh` carries `X-Requested-With: XMLHttpRequest` and no CSRF token; reload restores the session on a separate API host.
- [ ] Logout, then Back / reload: the app shows login, and `/auth/refresh` returns 401.
- [ ] Changing the password keeps this tab signed in and signs out a second browser.
- [ ] Disabling the user in another session signs this one out within the access-token lifetime (15 min) or at its next refresh.
