FROM node:22.22-alpine AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
ARG VITE_API_URL=""
ENV VITE_API_URL=${VITE_API_URL}
RUN npm run build

FROM node:22-alpine AS product-build

WORKDIR /product
COPY product/package.json product/package-lock.json ./
RUN npm ci

COPY product/ ./
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
COPY --from=product-build /product/dist/product /usr/share/nginx/html/product

EXPOSE 80
