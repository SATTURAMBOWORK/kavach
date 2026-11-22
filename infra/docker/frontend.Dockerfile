# Build context: ./frontend. Production image: the app is built once (type-checked, minified),
# then served by nginx, which also forwards /api/* to the API. For live reload while developing,
# use `npm run dev` instead (see README).

FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
# Build context is ./frontend, so the config is copied in by compose (see docker-compose.yml).
EXPOSE 80
