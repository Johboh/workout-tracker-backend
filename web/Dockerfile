# docker build web
FROM nginx:1.30-alpine
LABEL org.opencontainers.image.source=https://github.com/Johboh/workout-tracker-backend \
      org.opencontainers.image.description="Workout Tracker: the web page" \
      org.opencontainers.image.licenses=AGPL-3.0-only
# NGINX_ENTRYPOINT_LOCAL_RESOLVERS: the image's start script then fills in NGINX_LOCAL_RESOLVERS.
ENV BACKEND_URL=http://backend:8000 NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY index.html /usr/share/nginx/html/
COPY static /usr/share/nginx/html/static
EXPOSE 80
