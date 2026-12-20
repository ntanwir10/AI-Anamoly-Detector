FROM node:20-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.js ./
EXPOSE 8080
CMD ["node", "index.js"]


