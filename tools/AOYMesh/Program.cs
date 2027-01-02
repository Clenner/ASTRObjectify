// AOYMesh: export a cooked StaticMesh to OBJ using CUE4Parse.
// Mirrors AOYTrade: one small .NET helper built by the installer, called by AOY.
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.FileProvider.Objects;
using CUE4Parse.MappingsProvider;
using CUE4Parse.UE4.Assets.Exports;
using CUE4Parse.UE4.Assets.Exports.StaticMesh;
using CUE4Parse.UE4.Objects.Core.Misc;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion;
using CUE4Parse_Conversion.Meshes;
using CUE4Parse_Conversion.Meshes.PSK;
using CUE4Parse_Conversion.UEFormat;
using CUE4Parse.UE4.Versions;

// Always UTF-8, so names keep their letters whatever language Windows is in.
Console.SetOut(new StreamWriter(Console.OpenStandardOutput(),
    new System.Text.UTF8Encoding(false)) { AutoFlush = true });
Console.SetError(new StreamWriter(Console.OpenStandardError(),
    new System.Text.UTF8Encoding(false)) { AutoFlush = true });

string? contentDir = null;
string? objectPath = null;
string? outDir = null;

for (int i = 0; i < args.Length; i++)
{
    switch (args[i])
    {
        case "--content": contentDir = args[++i]; break;
        case "--object": objectPath = args[++i]; break;
        case "--out": outDir = args[++i]; break;
        case "--help":
            Console.WriteLine("Usage: AOYMesh --content <dir> --object <game path> --out <dir>");
            return 0;
        default:
            Console.Error.WriteLine("Unknown argument: " + args[i]);
            return 2;
    }
}

if (contentDir is null || objectPath is null || outDir is null)
{
    Console.Error.WriteLine("Usage: AOYMesh --content <dir> --object <game path> --out <dir>");
    return 2;
}
if (!Directory.Exists(contentDir))
{
    Console.Error.WriteLine("Content directory not found: " + contentDir);
    return 4;
}

try
{
    var versions = new VersionContainer(EGame.GAME_UE4_27);
    using var provider = new DefaultFileProvider(contentDir, SearchOption.TopDirectoryOnly,
        true, versions);
    provider.Initialize();

    UObject obj;
    try
    {
        obj = provider.LoadObject(objectPath);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine("Load failed: " + ex.Message);
        return 5;
    }

    if (obj is not UStaticMesh mesh)
    {
        Console.Error.WriteLine("Not a static mesh: " + obj.GetType().Name);
        return 6;
    }

    Directory.CreateDirectory(outDir);
    var options = new ExporterOptions
    {
        LodFormat = ELodFormat.FirstLod,
        MeshFormat = EMeshFormat.ActorX,
        ExportMaterials = false,
    };
    var exporter = new Exporter(mesh, options);
    var ok = exporter.TryWriteToDir(new DirectoryInfo(outDir), out var label, out var path);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        ok, label, file = path, type = obj.GetType().Name,
    }));
    return ok ? 0 : 7;
}
catch (Exception ex)
{
    Console.Error.WriteLine("Export failed: " + ex.GetType().Name + ": " + ex.Message);
    return 1;
}



