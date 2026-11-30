# ClaimGraph web UI: built once with Node, then served as static files.
# Built from the repository root (see docker-compose.yml) because the UI bundles
# the sample investigation in examples/demo-wire-story.json.
FROM node:22-alpine AS build
WORKDIR /ui/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
COPY examples/demo-wire-story.json /ui/examples/demo-wire-story.json
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /ui/frontend/dist /usr/share/nginx/html
EXPOSE 80
