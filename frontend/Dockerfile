# Built from the repository root (see docker-compose.yml): builds the Vue app,
# then ships it inside nginx together with the nginx config.

FROM node:22-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG VITE_KEYCLOAK_URL
ENV VITE_KEYCLOAK_URL=${VITE_KEYCLOAK_URL}
ARG VITE_APP_NAME=Lens
ENV VITE_APP_NAME=${VITE_APP_NAME}
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx/templates/ /etc/nginx/templates/
COPY --from=build /app/dist /usr/share/nginx/html
