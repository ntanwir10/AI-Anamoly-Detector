FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY public ./public
COPY src ./src
COPY postcss.config.js tailwind.config.js ./
ARG REACT_APP_BFF_URL
RUN npm run build

FROM node:20-alpine
WORKDIR /app
COPY --from=build /app /app
ENV PORT=3000
EXPOSE 3000
CMD ["npm", "start"]


