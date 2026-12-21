const fs = require('fs');
const path = require('path');
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);
const queryStringBasePath = path.resolve(__dirname, 'node_modules/query-string/base.js');

config.resolver.resolveRequest = (context, moduleName, platform) => {
  // expo-router (SDK 57) imports `query-string` via `__importStar(require("query-string"))`
  // expecting named exports (`parse`, `stringify`), while `query-string@9` `index.js` only
  // default-exports the namespace from `./base.js`. Pointing `query-string` directly at
  // `./base.js` preserves all named exports cleanly alongside the security override.
  if (moduleName === 'query-string' && fs.existsSync(queryStringBasePath)) {
    return {
      filePath: queryStringBasePath,
      type: 'sourceFile',
    };
  }
  return context.resolveRequest(context, moduleName, platform);
};

module.exports = config;
