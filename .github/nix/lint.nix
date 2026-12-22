let
  pkgs = import (builtins.fetchTarball
    (builtins.fromJSON (builtins.readFile ./nixpkgs.json))) {
      config = {};
      overlays = [];
    };
  hashes = {
    "checkpatch.pl" = "sha256-GOpzBRS/Z9GCqnACDkoXjOr7vkXaXUG9s1jrBX6W3VE=";
    "spelling.txt" = "sha256-7fxseRZBk+UJ6PR3CxR5eQlh6y8EDFhl1TBa5dQ4xkw=";
    "const_structs.checkpatch" =
      "sha256-58z9AHy0VXDYopYLn3EfPnImR1hYYJI6rcJ8wpHgZeM=";
  };
  revision = "adc218676eef25575469234709c2d87185ca223a";
  files = pkgs.lib.mapAttrs (name: hash: pkgs.fetchurl {
    url = "https://raw.githubusercontent.com/torvalds/linux/"
      + "${revision}/scripts/${name}";
    inherit hash;
  }) hashes;
  # checkpatch looks for its dictionaries next to the resolved script path.
  checkpatch = pkgs.runCommand "checkpatch" {} ''
    mkdir "$out"
    ${pkgs.lib.concatMapAttrsStringSep "\n"
      (name: path: "cp ${path} $out/${name}") files}
  '';
in pkgs.mkShell {
  packages = with pkgs; [ git gitlint perl actionlint shellcheck ];
  CHECKPATCH = "${checkpatch}/checkpatch.pl";
}
