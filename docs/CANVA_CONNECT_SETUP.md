# Canva Connect setup

Canva is an optional per-user integration. Users can still create, preview and download RevelaAI artifacts when Canva is not configured or a user has not granted consent.

## Create the Canva integration

1. Create a Canva Connect integration in the Canva Developer Portal.
2. Add this exact OAuth redirect URI to the integration:

   `https://revelaai.onrender.com/api/artifacts/canva/callback`

   Use the deployed RevelaAI API host if it differs.
3. Request only the scopes used by the integration:
   - `design:content:write`
   - `design:content:read`
   - `design:meta:read`

## Server environment

Set these secrets on the RevelaAI backend only. Do not add them to Vite variables, Android configuration, or frontend source.

| Variable | Purpose |
| --- | --- |
| `CANVA_CLIENT_ID` | Canva Connect client ID |
| `CANVA_CLIENT_SECRET` | Canva Connect client secret |
| `CANVA_REDIRECT_URI` | Exact backend callback URL registered in Canva |
| `CANVA_TOKEN_ENCRYPTION_KEY` | Random server secret of at least 32 bytes; used to derive the Fernet encryption key |
| `CANVA_SCOPES` | Optional space-separated scopes; defaults to the three scopes above |
| `CANVA_FRONTEND_RETURN_URL` | Optional frontend page to receive `canva_connection=connected` or an error code after OAuth |

Generate a dedicated encryption secret, for example with Python:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Back up the encryption secret securely. Replacing it without decrypting/re-encrypting stored credentials makes existing Canva connections unreadable and users must reconnect.

## Artifact import behavior

- RevelaAI stores the original artifact in its existing private signed-file store first.
- If the owner has connected Canva, RevelaAI starts an asynchronous Canva import and records the import job ID.
- The client polls `GET /api/artifacts/{id}/canva` until Canva returns a design ID and edit URL.
- Canva edit URLs are temporary; the backend refreshes them through the design metadata endpoint when needed.
- When Canva is not connected or import is unsupported/unavailable, the normal RevelaAI download remains available.
- Canva Connect imports supported document formats such as PDF, DOCX, PPTX and XLSX. The current image-generation export pipeline also provides a PDF fallback, but that PDF is rasterized by the existing renderer and may arrive in Canva as a single visual element rather than separately editable text and shapes.
- Canva exports are generated formats (PDF, PNG, JPG, GIF, MP4 and PPTX); Canva does not expose a proprietary editable Canva file download.

## Smoke-test checklist

- [ ] Verify Canva OAuth callback URL matches exactly.
- [ ] Sign in as two different RevelaCode users and connect separate Canva accounts.
- [ ] Confirm database values contain encrypted token bytes, never plaintext tokens.
- [ ] Create a PDF, PPTX, DOCX and XLSX; confirm import job reaches success and returns a Canva design URL.
- [ ] Create an image; confirm the PDF fallback imports and the original PNG/JPG downloads remain available.
- [ ] Test cancelled consent, expired state, refresh-token rotation and a disconnected Canva account.
- [ ] Confirm no Canva secret or token appears in browser network responses, local storage or frontend builds.
