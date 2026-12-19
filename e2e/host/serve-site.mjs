/**
 * Static server for the public website (ADR 0087 step 2): serves the build in `site/dist/` the way
 * any static host does (`/` is the Dutch page, `/en/` the English one), so the site's own pages
 * are checked in the same lane as the product's. No dependencies: Node's own http server.
 *
 * SITE_DIST is the folder of the build (default `../site/dist` next to e2e/) and SITE_HOST_PORT the
 * port (default 8002). Without a build the server still starts and answers 404; tests/site.spec.ts
 * then fails in CI and skips on a developer's machine, so a missing build is never mistaken for a pass.
 * The host's own response headers (`.htaccess`, TransIP) are not reproduced: the page carries its
 * Content-Security-Policy as a meta tag (ADR 0087 point 3), and that is what is under test.
 */
import { existsSync, readFileSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const port = Number(process.env.SITE_HOST_PORT ?? 8002);
const root = normalize(process.env.SITE_DIST ?? fileURLToPath(new URL('../../site/dist', import.meta.url))).replace(/[\\/]+$/, '');
const types = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.webm': 'video/webm',
  '.vtt': 'text/vtt; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
  '.xml': 'application/xml',
};

/** The file a request path names, or null: a folder serves its index.html, nothing leaves the root. */
function resolve(pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname);
  } catch {
    return null; // a malformed escape is a path that names nothing
  }
  const target = normalize(join(root, decoded));
  if (target !== root && !target.startsWith(root + sep)) return null;
  const file = existsSync(target) && statSync(target).isDirectory() ? join(target, 'index.html') : target;
  return existsSync(file) && statSync(file).isFile() ? file : null;
}

createServer((request, response) => {
  let pathname;
  try {
    // `new URL` refuses a target such as `//`, which would otherwise end the server.
    pathname = new URL(`http://localhost:${port}${request.url ?? '/'}`).pathname;
  } catch {
    response.writeHead(400, { 'content-type': 'text/plain' }).end('bad request');
    return;
  }
  // Playwright's webServer waits for this: the server is up, whether or not a build exists.
  if (pathname === '/__up') {
    response.writeHead(200, { 'content-type': 'text/plain' }).end('ok');
    return;
  }
  const file = resolve(pathname);
  if (!file) {
    response.writeHead(404, { 'content-type': 'text/plain' }).end('not found');
    return;
  }
  let body;
  try {
    body = readFileSync(file);
  } catch {
    // The build changed between the check and the read: the file is gone, not the server.
    response.writeHead(404, { 'content-type': 'text/plain' }).end('not found');
    return;
  }
  response.writeHead(200, { 'content-type': types[extname(file)] ?? 'application/octet-stream' }).end(body);
}).listen(port, () => console.log(`website build ${root} on http://localhost:${port}`));
