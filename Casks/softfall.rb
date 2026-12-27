cask "softfall" do
  arch arm: "arm64"

  version "0.8.0"
  sha256 "9d84ba4186d89bb4c38a1d4d1183cdb681a9ca588b04500ac9a603c859b8422a"

  url "https://github.com/avifenesh/softfall/releases/download/v#{version}/Softfall-mac-#{arch}.zip"
  name "Softfall"
  desc "Voice orb for Mac that works with any model"
  homepage "https://github.com/avifenesh/softfall"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on formula: "uv"
  depends_on arch: :arm64
  depends_on macos: ">= :sequoia"

  app "Softfall.app"

  caveats <<~EOS
    Install the matching CLI and set up speech before opening the app:
      uv tool install softfall==#{version}
      softfall setup --no-app
  EOS

  zap trash: [
    "~/.config/softfall",
    "~/.local/share/softfall",
  ]
end
