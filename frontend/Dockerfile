# Three stages, one Dockerfile:
#   dev   - Vite dev server with live reload (docker compose uses `target: dev`)
#   build - compiles the static files
#   prod  - nginx serves them and forwards /api to the backend (the default target)

# ---------- dev ----------
FROM node:22-alpine AS dev
WORKDIR /app
# Install dependencies first so Docker caches this layer until package files change.
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
EXPOSE 5173
# --host 0.0.0.0 so the browser on your laptop can reach the server inside the container.
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]

# ---------- build ----------
FROM dev AS build
RUN npm run build

# ---------- prod ----------
# "unprivileged" variant: nginx runs as a normal user (uid 101) on port 8080, not as root.
FROM nginxinc/nginx-unprivileged:1.29-alpine AS prod
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY nginx/40-runtime-config.sh /docker-entrypoint.d/40-runtime-config.sh
COPY --from=build /app/dist /usr/share/nginx/html

# Settings read at container start (not baked in), so one image fits every environment.
# BACKEND_URL: nginx's resolver doesn't use resolv.conf "search" domains, so in
# Kubernetes give the full name, e.g. http://backend.memoory.svc.cluster.local:8000
# NGINX_ENTRYPOINT_LOCAL_RESOLVERS: the image reads the DNS server from resolv.conf.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 \
    BACKEND_URL=http://backend:8000 \
    API_URL=/api \
    GOOGLE_CLIENT_ID=""

USER root
# The start script writes config.js into the web root, so nginx's user must own it.
RUN chmod +x /docker-entrypoint.d/40-runtime-config.sh && chown -R 101:101 /usr/share/nginx/html
USER 101
EXPOSE 8080
