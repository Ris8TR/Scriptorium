module.exports = {
  run: [{
    method: "script.stop",
    params: {
      uri: ["start.js"]
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/annotated_script.json"
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/voice_config.json"
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/state.json"
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/config.json"
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/chunks.json"
    }
  }, {
    method: "fs.rm",
    params: {
      path: "../data/voicelines"
    }
  }]
}
