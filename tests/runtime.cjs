const path = require('node:path');
module.exports = function runtime(episode) {
  const bench = path.resolve(process.env.YOUTUBE_WORKBENCH_ROOT || process.env.YOUTUBE_STUDIO_CACHE || path.join(__dirname, '..', 'workbench'));
  for (const namespace of ['episodes', 'examples']) {
    if (path.dirname(episode) === path.join(bench, namespace)) {
      return path.join(bench, 'runtime', namespace, path.basename(episode));
    }
  }
  if (!process.env.YOUTUBE_WORKBENCH_ROOT) return episode;
  const works = path.resolve(process.env.YOUTUBE_WORKS_ROOT || process.cwd());
  if (path.dirname(episode) === path.join(works, 'episodes')) {
    return path.join(bench, 'runtime', 'episodes', path.basename(episode));
  }
  return episode;
};
