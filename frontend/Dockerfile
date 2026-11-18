# Interfaz PIRIS (A7): se compila con Node y se sirve con nginx, que además reenvía /api y /ws al backend.
# Así `docker compose up` levanta la demo entera y no hace falta Node ni conexión a internet el día de la demo
# (las imágenes se construyen antes, con red: `docker compose build`).

FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
