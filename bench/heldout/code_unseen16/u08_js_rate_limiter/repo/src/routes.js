export function router(routes) {
  return function route(req, res) {
    const handler = routes[`${req.method} ${req.url.split("?")[0]}`];
    if (!handler) {
      res.statusCode = 404;
      return res.end("Not Found");
    }
    return handler(req, res);
  };
}
