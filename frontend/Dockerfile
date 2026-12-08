# yfood-frontend : construction de l'application Vue (Node), puis service statique (nginx).
FROM node:22-alpine AS build
WORKDIR /src
COPY package.json package-lock.json* ./
ENV npm_config_fetch_timeout=600000 npm_config_fetch_retries=6 npm_config_fetch_retry_maxtimeout=120000
RUN if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
COPY . .
ARG VITE_API_BASE=""
ARG VITE_TILE_URL="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ENV VITE_API_BASE=$VITE_API_BASE VITE_TILE_URL=$VITE_TILE_URL
RUN npm run build

FROM nginx:1.27-alpine
# Gabarit : YFOOD_API_UPSTREAM et TILE_HOST sont injectés au démarrage (envsubst de l'image nginx).
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /src/dist /usr/share/nginx/html
ENV YFOOD_API_UPSTREAM=http://yfood-api:8000 TILE_HOST="" NGINX_ENVSUBST_FILTER="^(YFOOD_API_UPSTREAM|TILE_HOST)$"
EXPOSE 8080
