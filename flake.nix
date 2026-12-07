{
  description = "ALPORA - Modern Wayland & Hyprland Desktop Environment Shell";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
        python = pkgs.python3;
        pythonPackages = python.pkgs;
      in
      {
        packages.default = pythonPackages.buildPythonApplication {
          pname = "alpora";
          version = "1.3.0";
          src = ./.;
          pyproject = true;

          build-system = [
            pythonPackages.setuptools
          ];

          dependencies = [
            pythonPackages.pillow
            pythonPackages.pyyaml
          ];

          propagatedBuildInputs = [
            pkgs.quickshell
            pkgs.brightnessctl
            pkgs.wireplumber
            pkgs.networkmanager
            pkgs.wl-clipboard
          ];

          doCheck = false;

          meta = with pkgs.lib; {
            description = "Fast, coherent, multi-theme desktop environment and QuickShell companion for Hyprland";
            homepage = "https://github.com/pnam-it309/alpora";
            license = licenses.mit;
            platforms = platforms.linux;
            mainProgram = "poly-shell";
          };
        };

        apps.default = {
          type = "app";
          program = "${self.packages.${system}.default}/bin/poly-shell";
        };

        devShells.default = pkgs.mkShell {
          buildInputs = [
            python
            pythonPackages.pillow
            pythonPackages.pyyaml
            pythonPackages.ruff
            pkgs.quickshell
            pkgs.qt6.qtdeclarative
            pkgs.git
          ];

          shellHook = ''
            export PYTHONPATH="$PWD:$PYTHONPATH"
            echo "ALPORA Nix Development Environment Loaded."
          '';
        };
      }
    );
}
