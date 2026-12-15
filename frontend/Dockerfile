# Development image: runs the Vite dev server with live reload.
# A production image (static build served by nginx) comes with the deployment PR.
FROM node:22-alpine

WORKDIR /app

# Install dependencies first so Docker caches this layer until package files change.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 5173
# --host 0.0.0.0 so the browser on your laptop can reach the server inside the container.
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
