# Heimdall frontend -- Next.js, built to standalone output so the runtime stage is just
# node + server.js. Multi-stage: deps (npm ci) -> builder (next build) -> runner.
#
# NEXT_PUBLIC_API_URL is baked at build time. The image default matches the docker-compose
# backend (browser on the host -> http://localhost:8000/api) and is overridable at build
# time. Host .env.local is deliberately EXCLUDED from the build context (.dockerignore) so
# a dev-machine env file can never leak into the image.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1
RUN addgroup -S nodejs && adduser -S nextjs -G nodejs
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
