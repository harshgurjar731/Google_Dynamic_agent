/** The standalone HTML page returned when SSR fails catastrophically. Self-contained: inline styles only. */
export function renderErrorPage(): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>This page didn't load</title>
<style>
  :root { color-scheme: dark light; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
    background: #0b0b0f; color: #e7e7ea; padding: 24px; }
  .card { max-width: 440px; width: 100%; text-align: center; padding: 40px 32px; border-radius: 16px;
    background: #15151b; border: 1px solid #26262e; box-shadow: 0 20px 60px rgba(0,0,0,.4); }
  h1 { font-size: 22px; margin: 0 0 12px; font-weight: 600; }
  p { margin: 0 0 28px; color: #a1a1aa; line-height: 1.55; font-size: 15px; }
  .actions { display: flex; gap: 12px; justify-content: center; flex-wrap: wrap; }
  button, a { font: inherit; font-size: 14px; font-weight: 500; padding: 10px 18px; border-radius: 10px;
    cursor: pointer; text-decoration: none; }
  button { background: #f97316; color: #fff; border: 0; }
  button:hover { background: #ea580c; }
  a { color: #e7e7ea; border: 1px solid #33333d; background: transparent; }
  a:hover { background: #1d1d25; }
</style>
</head>
<body>
  <div class="card">
    <h1>This page didn't load</h1>
    <p>Something went wrong on our end. You can try refreshing or head back home.</p>
    <div class="actions">
      <button type="button" onclick="location.reload()">Try again</button>
      <a href="/">Go home</a>
    </div>
  </div>
</body>
</html>`;
}
