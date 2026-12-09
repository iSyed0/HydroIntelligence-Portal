# HydroAI dashboard image: build the React app with Node, serve it with nginx.
# nginx also forwards /api and /health to the API container, so the browser uses one address.
FROM node:24-alpine AS build
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG VITE_BASEMAP_TILES=""
ARG VITE_BASEMAP_ATTRIBUTION=""
RUN npm run build

FROM nginx:stable-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 80
