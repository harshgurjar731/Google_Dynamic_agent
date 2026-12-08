# ---- build ----
FROM node:22-slim AS build
COPY --from=oven/bun:1 /usr/local/bin/bun /usr/local/bin/bun
WORKDIR /app
COPY package.json bun.lock* bunfig.toml ./
# Not frozen: bun.lock is not always regenerated with package.json edits; its pins are reused where they match.
RUN bun install --network-concurrency 16 --concurrent-scripts 2
COPY . .
ENV NITRO_PRESET=node-server
RUN npx vite build

# ---- run ----
FROM node:22-slim
ENV NODE_ENV=production HOST=0.0.0.0 PORT=3000
WORKDIR /app
COPY --from=build --chown=node:node /app/.output ./.output
USER node
EXPOSE 3000
# Probe a static file: probing a page starts an SSR stream the probe never reads.
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD node -e "fetch('http://127.0.0.1:3000/robots.txt').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", ".output/server/index.mjs"]
