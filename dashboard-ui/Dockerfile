FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY public ./public
COPY src ./src
COPY postcss.config.js tailwind.config.js ./
ARG REACT_APP_BFF_URL
RUN npm run build

FROM nginx:1.30.8-alpine
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/build /usr/share/nginx/html
USER nginx
EXPOSE 3000
