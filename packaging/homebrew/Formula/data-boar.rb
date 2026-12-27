# Homebrew formula for Data Boar (#1425).
# Own tap (DataBoar/homebrew-databoar) — not homebrew-core.
# Host interpreter: Homebrew python@3.13 + pip into a venv.
# Does NOT embed CPython (unlike Linux nfpm / Void xbps channel-a packages).
#
# Bump url + sha256 after each PyPI publish:
#   uv run python scripts/homebrew_formula_bump.py --write
class DataBoar < Formula
  include Language::Python::Virtualenv

  desc "Discover personal and sensitive data across files, databases, and APIs"
  homepage "https://github.com/DataBoar/data-boar"
  url "https://files.pythonhosted.org/packages/04/b3/6eb465c7e34bda09c4251e82fe3564dd0c59c1c0aafad3fe5e6e434c0873/data_boar-1.8.1.post1.tar.gz"
  sha256 "20877d7567e1524a4dcef33a306eb1d954ccd5eae27121ce0e92d251ca682d42"
  license "BSD-3-Clause"

  livecheck do
    url "https://pypi.org/pypi/data-boar/json"
    strategy :json do |json|
      json["info"]["version"]
    end
  end

  depends_on "python@3.13"
  # cbor2 (via webauthn>=3.0.0) ships a prebuilt macOS wheel with no spare
  # Mach-O header room; Homebrew's post-install dylib rewrite then fails with
  # MachO::HeaderPadError (#2156). Building it from source routes the link
  # through Homebrew's compiler shim, which adds -headerpad_max_install_names.
  # cbor2 is a setuptools-rust extension, so the rust toolchain is needed.
  depends_on "rust" => :build

  def install
    virtualenv_create(libexec, "python3.13")
    python = libexec/"bin/python"
    # std_pip_args is --no-deps --no-build-isolation --no-binary=:all: (resource
    # model). This tap lets pip fetch hatchling for the sdist plus runtime wheels.
    # Build cbor2 from its sdist (#2156): the prebuilt macOS wheel cannot be
    # relocated by Homebrew's dylib rewrite.
    ENV.append "LDFLAGS", "-Wl,-headerpad_max_install_names"
    system "python3.13", "-m", "pip", "--python", python, "install", "--verbose", "--no-binary", "cbor2", "."
    bin.install_symlink libexec/"bin/data-boar"
  end

  def caveats
    <<~EOS
      Base install only (PyPI extras are not bundled). Connector extras, for example:

        #{opt_libexec}/bin/pip install "data-boar[sql-community]"

      This tap uses Homebrew's Python, not an embedded interpreter.
    EOS
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/data-boar --version")

    log = testpath/"demo.log"
    pid = spawn(bin/"data-boar", "--demo", [:out, :err] => log.to_s)
    begin
      tmp = ENV.fetch("TMPDIR", Dir.tmpdir)
      demo_db = File.join(tmp, "data_boar_demo", "audit_results.db")
      90.times do
        break if File.exist?(demo_db)

        sleep 2
      end
      assert_path_exists demo_db, "demo workspace DB missing; see #{log}"
    ensure
      begin
        Process.kill("TERM", pid)
        Process.wait(pid)
      rescue Errno::ESRCH, Errno::ECHILD
        nil
      end
    end
  end
end
