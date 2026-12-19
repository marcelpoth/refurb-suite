FROM nginx:1.27-alpine
RUN apk add --no-cache openssl gettext
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY entrypoint.sh /docker-entrypoint.d/40-refurb.sh
RUN chmod +x /docker-entrypoint.d/40-refurb.sh
