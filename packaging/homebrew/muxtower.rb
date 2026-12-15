# The Homebrew formula's template. scripts/homebrew/render.py composes the tap's Formula/muxtower.rb from it, with
# the sdist's url and sha256 and the resources the release candidate resolved (docs/release.md › Homebrew). Edit
# the formula here: the tap's copy is generated and overwritten on every release.
class Muxtower < Formula
  include Language::Python::Virtualenv

  desc "Approve and drive coding agents running in tmux, from your phone"
  homepage "https://github.com/jiaton/muxtower"
  url "@@URL@@"
  sha256 "@@SHA256@@"
  license "Apache-2.0"

  depends_on "certifi"
  depends_on "cryptography"
  depends_on "libyaml"
  depends_on "pydantic"
  depends_on "python@3.14"
  depends_on "tmux"

  # Bottled in homebrew-core (no Rust to build); watchfiles serves only uvicorn's --reload, which muxtower never uses.
  pypi_packages exclude_packages: %w[certifi cryptography pydantic watchfiles]

@@RESOURCES@@
  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match "muxtower #{version}", shell_output("#{bin}/muxtower --version")
  end
end
