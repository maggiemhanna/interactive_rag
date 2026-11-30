// Local dev stub; overwritten at container startup by infra/docker/entrypoint-frontend.sh in Cloud Run.
window.__ENV__ = Object.assign(
  {
    ENABLE_EMAIL_AUTH: '',
    ALLOW_SELF_SIGNUP: '',
  },
  window.__ENV__ || {}
);
