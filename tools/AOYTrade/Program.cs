// AOYTrade: minuscule UAssetAPI helper for ASTRObjectify.
// Loads a cooked .uasset through UAssetAPI instead of raw-byte parsing.
// Commands:
//   verify <file.uasset>                                     load + VerifyBinaryEquality, print JSON summary
//   dump <file.uasset>                                       print table rows as JSON
//   sections <file.uasset>                                  print trade sections as JSON
//   resolve <file.uasset> <name>                             print the import ref for a name
//   get <f> <ExportName.Prop[key]...>                        read one property as JSON (generic)
//   set <f> <ExportName.Prop[key]...> <json-value>           replace one existing leaf value (generic)
//   set-value <f> <sec> <item> <v>                           set one trade value
//   set-values <f> [<sec> <item> <v>]...                     set many (single load+save)
//   add-row <f> <sec> <item> <v>                             append a trade row
//   add-rows <f> <sec> <rows.json>                           append many trade rows (adds imports)
//   remove-row <f> <sec> <item>                              delete a trade row
//   add-section <f> <key_ref>                                append an empty trade section
//   remove-section <f> <key_ref>                             delete a trade section
//   trade-set-order <f> <order.json>                         reorder trade sections/rows (map order)
//   recipe <f> <ExportName> get                              print ConstructionRecipe ingredients
//   recipe <f> <ExportName> set-count <i> <n>                set one ingredient count
//   recipe <f> <ExportName> add <ref> <n>                    append an ingredient
//   recipe <f> <ExportName> remove <i>                       delete an ingredient
//   imports <file.uasset>                                    print the import map
//   refpaths <f> <ExportName> <PropPath>                     resolve an object-ref array
//   printer <f> <ExportName.PropPath> [content_root]         resolve a printer's craftables + recipes
//   printer-set <f> <ExportName.PropPath> <refs.json>        set a printer's blueprint list/order
//   scan-bools <dir> <boolProp> [boolProp...]                list assets whose exports carry any bool prop
//   catalog <files.json>                                     read ItemCatalogData rows for many item assets
//   display-names <files.json>                               resolve item display names (string tables)
//   ensure-int <f> <ExportName> <PropName> <int>             set an int prop, adding it if missing
//   add-import <f> <object_path>                             ensure an import and print its ref
//   bytecode <file.uasset> [name-filter]                     dump parsed blueprint bytecode as JSON
// Refs are import indices as integers (e.g. -43); values are floats.
// Path syntax: dot-separated property names; [n] indexes into a map
// (matched by object ref, then int value) or an array.
using UAssetAPI;
using UAssetAPI.ExportTypes;
using UAssetAPI.Kismet;
using UAssetAPI.Kismet.Bytecode;
using UAssetAPI.PropertyTypes.Objects;
using UAssetAPI.PropertyTypes.Structs;
using UAssetAPI.UnrealTypes;
using Kismet = UAssetAPI.Kismet.Bytecode.Expressions;
using Kx = UAssetAPI.Kismet.Bytecode.KismetExpression;

// Always UTF-8, so names keep their letters whatever language Windows is in.
Console.SetOut(new StreamWriter(Console.OpenStandardOutput(),
    new System.Text.UTF8Encoding(false)) { AutoFlush = true });
Console.SetError(new StreamWriter(Console.OpenStandardError(),
    new System.Text.UTF8Encoding(false)) { AutoFlush = true });

if (args.Length < 2)
{
    Console.Error.WriteLine("Usage: AOYTrade <verify|dump> <file.uasset>");
    return 2;
}

string command = args[0];
string path = Path.GetFullPath(args[1]);

// How many bytes follow the flags of every function the game loads.
const int FunctionTailSize = 8;
// And how many follow every model part: how many LODs were painted by hand.
const int ModelTailSize = 4;
// All the game reads of a model's walking-path data.
const int WalkingPathTailSize = 32;

if (command == "reflect")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade reflect <any-file> <FullTypeName>");
        return 2;
    }
    var rt = typeof(UAsset).Assembly.GetType(args[2]);
    if (rt == null)
    {
        foreach (var candidate in typeof(UAsset).Assembly.GetTypes()
                     .Where(x => x.FullName != null
                         && x.FullName.Contains(args[2],
                             StringComparison.OrdinalIgnoreCase)))
            Console.WriteLine("match " + candidate.FullName);
        return 4;
    }
    var flags = System.Reflection.BindingFlags.Public
        | System.Reflection.BindingFlags.NonPublic
        | System.Reflection.BindingFlags.Instance
        | System.Reflection.BindingFlags.Static;
    Console.WriteLine("type " + rt.FullName + " base " + rt.BaseType);
    foreach (var c in rt.GetConstructors())
    {
        Console.WriteLine("  ctor(" + string.Join(", ",
            c.GetParameters().Select(x => x.ParameterType.Name + " " + x.Name)) + ")");
    }
    foreach (var f in rt.GetFields(flags))
        Console.WriteLine("  field " + f.FieldType.Name + " " + f.Name);
    foreach (var pr in rt.GetProperties())
        Console.WriteLine("  prop " + pr.PropertyType.Name + " " + pr.Name);
    foreach (var m in rt.GetMethods(flags))
    {
        if (m.DeclaringType != rt || m.IsSpecialName)
            continue;
        Console.WriteLine("  method " + m.ReturnType.Name + " " + m.Name + "("
            + string.Join(", ", m.GetParameters()
                .Select(x => x.ParameterType.Name + " " + x.Name)) + ")");
    }
    return 0;
}


// Export names are not always predictable from the item path (for example
// NanoCarbonAlloy's CDO is Default__NanocarbonAlloy_C). "*" means "find the
// Class Default Object", which is the Default__ export with serialized data.
static NormalExport? FindCdoExport(UAsset a, string exportName)
{
    foreach (var exp in a.Exports)
    {
        if (exp is not NormalExport ne || ne.Data == null) continue;
        string name = ne.ObjectName.ToString();
        if (exportName.Length == 0 || exportName == "*")
        {
            if (name.StartsWith("Default__", StringComparison.Ordinal))
                return ne;
        }
        else if (name == exportName)
        {
            return ne;
        }
    }
    return null;
}

// The game picks AltConstructionRecipe over ConstructionRecipe when the item
// sets bHasAltConstructionRecipe (for example the Atmospheric Condenser). The
// game only exposes GetConstructionRecipe(), so AOY has to mirror that choice
// or it edits a recipe the game never uses.
static string RecipePropertyName(UAsset a, string exportName)
{
    var exp = FindCdoExport(a, exportName);
    if (exp?.Data != null)
    {
        foreach (var p in exp.Data)
        {
            if (p is BoolPropertyData flag
                && p.Name.ToString() == "bHasAltConstructionRecipe")
                return flag.Value ? "AltConstructionRecipe" : "ConstructionRecipe";
        }
    }
    return "ConstructionRecipe";
}

if (command == "scan-bools")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade scan-bools <root-dir> <boolProp> [boolProp...]");
        return 2;
    }
    if (!Directory.Exists(path))
    {
        Console.Error.WriteLine($"Not a directory: {path}");
        return 1;
    }
    var wantedProps = new HashSet<string>(args.Skip(2), StringComparer.Ordinal);
    var boolHits = new List<object>();
    foreach (var file in Directory.EnumerateFiles(path, "*.uasset", SearchOption.AllDirectories))
    {
        UAsset scanned;
        try { scanned = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }
        var found = new List<string>();
        foreach (var exp in scanned.Exports)
        {
            if (exp is not NormalExport ne || ne.Data == null) continue;
            foreach (var prop in ne.Data)
            {
                if (prop is BoolPropertyData && wantedProps.Contains(prop.Name.ToString()))
                    found.Add(prop.Name.ToString());
            }
        }
        if (found.Count > 0)
            boolHits.Add(new { file, props = found.Distinct().OrderBy(x => x, StringComparer.Ordinal).ToArray() });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = path, hits = boolHits }));
    return 0;
}

if (command == "catalog")
{
    if (!File.Exists(path))
    {
        Console.Error.WriteLine($"Catalog list not found: {path}");
        return 1;
    }
    var catalogFiles = new List<string>();
    try
    {
        using var cdoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(path));
        if (cdoc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in cdoc.RootElement.EnumerateArray())
                if (e.GetString() is string s) catalogFiles.Add(s);
        }
        else if (cdoc.RootElement.TryGetProperty("files", out var farr)
                 && farr.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in farr.EnumerateArray())
                if (e.GetString() is string s) catalogFiles.Add(s);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad catalog list JSON: {ex.Message}");
        return 2;
    }

    var catalogEntries = new List<object>();
    var tableCache = new Dictionary<string, FStringTable?>();
    foreach (var file in catalogFiles)
    {
        UAsset itemAsset;
        try { itemAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }

        string? contentRoot = FindContentRoot(file);
        string package = "";
        if (contentRoot != null)
        {
            string rel = Path.GetRelativePath(contentRoot, file)
                .Replace('\\', '/');
            if (rel.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
                rel = rel[..^7];
            package = "/Game/" + rel;
        }
        string displayName = contentRoot != null
            ? ResolveDisplayName(itemAsset, contentRoot, tableCache)
            : "";

        foreach (var exp in itemAsset.Exports)
        {
            if (exp is not NormalExport ne || ne.Data == null) continue;
            string exportName = exp.ObjectName.ToString();
            if (!exportName.StartsWith("ItemCatalogData", StringComparison.Ordinal)) continue;

            var props = ne.Data.ToDictionary(p => p.Name.ToString(), p => p);
            string category = "";
            if (props.TryGetValue("Category", out var cp) && cp is ObjectPropertyData co)
                category = ImportPackagePath(itemAsset, co.Value.Index);
            string baseItem = "";
            if (props.TryGetValue("BaseItemType", out var bp) && bp is ObjectPropertyData bo)
                baseItem = ImportPackagePath(itemAsset, bo.Value.Index);
            bool isBase = props.TryGetValue("bIsBaseItem", out var ip)
                          && ip is BoolPropertyData ib && ib.Value;
            int categorySeq = props.TryGetValue("CategorySequenceNumber", out var csp)
                              && csp is IntPropertyData csi ? csi.Value : 0;
            int variationSeq = props.TryGetValue("VariationSequenceNumber", out var vsp)
                               && vsp is IntPropertyData vsi ? vsi.Value : 0;
            string variantType = props.TryGetValue("VariantType", out var vp)
                                 && vp is EnumPropertyData ve ? ve.Value.ToString() : "";

            catalogEntries.Add(new
            {
                file,
                package,
                item_path = package.Length > 0
                    ? package + "/" + Path.GetFileNameWithoutExtension(file)
                    : "",
                display_name = displayName,
                catalog_export = exportName,
                category,
                category_name = category.Length > 0
                    ? category[(category.LastIndexOf('/') + 1)..]
                    : "",
                is_base = isBase,
                base_item = baseItem,
                category_sequence = categorySeq,
                variant_type = variantType,
                variation_sequence = variationSeq,
            });
            break;
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { entries = catalogEntries }));
    return 0;
}

if (command == "display-names")
{
    if (!File.Exists(path))
    {
        Console.Error.WriteLine($"Display list not found: {path}");
        return 1;
    }
    var nameFiles = new List<string>();
    try
    {
        using var ndoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(path));
        if (ndoc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in ndoc.RootElement.EnumerateArray())
                if (e.GetString() is string s) nameFiles.Add(s);
        }
        else if (ndoc.RootElement.TryGetProperty("files", out var narr)
                 && narr.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in narr.EnumerateArray())
                if (e.GetString() is string s) nameFiles.Add(s);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad display list JSON: {ex.Message}");
        return 2;
    }

    var nameEntries = new List<object>();
    var nameTableCache = new Dictionary<string, FStringTable?>();
    foreach (var file in nameFiles)
    {
        UAsset itemAsset;
        try { itemAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }
        string? contentRoot = FindContentRoot(file);
        string package = "";
        if (contentRoot != null)
        {
            string rel = Path.GetRelativePath(contentRoot, file).Replace('\\', '/');
            if (rel.EndsWith(".uasset", StringComparison.OrdinalIgnoreCase))
                rel = rel[..^7];
            package = "/Game/" + rel;
        }
        nameEntries.Add(new
        {
            file,
            package,
            item_path = package.Length > 0
                ? package + "/" + Path.GetFileNameWithoutExtension(file)
                : "",
            display_name = contentRoot != null
                ? ResolveDisplayName(itemAsset, contentRoot, nameTableCache)
                : "",
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { entries = nameEntries }));
    return 0;
}

if (command == "item-scan")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade item-scan <content-root> <files.json>");
        return 2;
    }
    if (!Directory.Exists(path))
    {
        Console.Error.WriteLine($"Not a directory: {path}");
        return 1;
    }
    var scanFiles = new List<string>();
    try
    {
        using var sdoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
        if (sdoc.RootElement.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in sdoc.RootElement.EnumerateArray())
                if (e.GetString() is string s) scanFiles.Add(s);
        }
        else if (sdoc.RootElement.TryGetProperty("files", out var sarr)
                 && sarr.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var e in sarr.EnumerateArray())
                if (e.GetString() is string s) scanFiles.Add(s);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad item list JSON: {ex.Message}");
        return 2;
    }

    var scanCache = new Dictionary<string, FStringTable?>();
    var parentAssets = new Dictionary<string, UAsset?>(StringComparer.OrdinalIgnoreCase);
    string? ContentFileFor(string objectPath)
    {
        if (!objectPath.StartsWith("/Game/", StringComparison.Ordinal))
            return null;
        var bits = objectPath.Substring("/Game/".Length)
            .Split('/', StringSplitOptions.RemoveEmptyEntries).ToList();
        if (bits.Count == 0) return null;
        int dot = bits[^1].IndexOf('.');
        if (dot >= 0) bits[^1] = bits[^1][..dot];
        if (bits.Count >= 2 && bits[^1] == bits[^2]) bits.RemoveAt(bits.Count - 1);
        if (bits.Count == 0) return null;
        return Path.Combine(new[] { path }.Concat(bits).ToArray()) + ".uasset";
    }
    // Shells and the crafted Fault Finder inherit their icon from a parent
    // class instead of setting WidgetIcon on their own default object.
    (string iconPath, string iconName)? FindInheritedIcon(UAsset start)
    {
        UAsset current = start;
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for (int depth = 0; depth < 12; depth++)
        {
            var cls = current.Exports.OfType<ClassExport>().FirstOrDefault();
            int superRef = cls?.SuperStruct?.Index ?? 0;
            if (superRef >= 0) break;
            string? superFile = ContentFileFor(ImportObjectPath(current, superRef));
            if (superFile == null || !seen.Add(superFile)) break;
            if (!parentAssets.TryGetValue(superFile, out var parent))
            {
                try
                {
                    parent = File.Exists(superFile)
                        ? new UAsset(superFile, EngineVersion.VER_UE4_27) : null;
                }
                catch { parent = null; }
                parentAssets[superFile] = parent;
            }
            if (parent == null) break;
            var parentCdo = FindItemPropertiesExport(parent);
            var iconProp = parentCdo?.Data?.OfType<ObjectPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "WidgetIcon");
            if (iconProp != null)
                return ResolveObjectRef(parent, iconProp.Value.Index);
            current = parent;
        }
        return null;
    }
    var scanItems = new List<object>();
    foreach (var file in scanFiles)
    {
        UAsset itemAsset;
        try { itemAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }
        var cdo = FindItemPropertiesExport(itemAsset);
        var catalog = FindItemCatalogExport(itemAsset);
        var (nameText, descriptionText) = ResolveItemTexts(itemAsset, path, scanCache);
        bool hasName = false, hasDescription = false, hasIcon = false, hasSquare = false;
        string iconPath = "", iconName = "";
        string pickupActorPath = "", pickupActorName = "";
        bool square = false;
        if (cdo?.Data != null)
        {
            foreach (var prop in cdo.Data)
            {
                string propName = prop.Name.ToString();
                if (propName == "Name" && prop is TextPropertyData)
                    hasName = true;
                else if (propName == "Description" && prop is TextPropertyData)
                    hasDescription = true;
                else if (propName == "WidgetIcon" && prop is ObjectPropertyData wi)
                {
                    hasIcon = true;
                    (iconPath, iconName) = ResolveObjectRef(itemAsset, wi.Value.Index);
                }
                else if (propName == "PickupActor" && prop is ObjectPropertyData pa)
                {
                    (pickupActorPath, pickupActorName) =
                        ResolveObjectRef(itemAsset, pa.Value.Index);
                }
                else if (propName == "UseSquareIconBackground" && prop is BoolPropertyData sb)
                {
                    hasSquare = true;
                    square = sb.Value;
                }
            }
        }
        if (!hasIcon)
        {
            var inherited = FindInheritedIcon(itemAsset);
            if (inherited != null)
            {
                hasIcon = true;
                iconPath = inherited.Value.iconPath;
                iconName = inherited.Value.iconName;
            }
        }
        string className = itemAsset.Exports.OfType<ClassExport>()
            .Select(export => export.ObjectName.ToString()).FirstOrDefault() ?? "";

        bool hasCategory = false, hasCategorySeq = false, hasVariationSeq = false;
        bool hasMesh = false, hasBaseItem = false;
        string categoryPath = "", categoryName = "";
        string meshPath = "", meshName = "";
        string baseItemPath = "", baseItemName = "";
        int categorySeq = 0, variationSeq = 0;
        // The game's own price for an item that doesn't write one.
        int unlockCost = 1000;
        bool creativeOnly = false;
        // Which side of its row's first item it is on: Pioneer is left.
        string variantSide = "left";
        if (catalog?.Data != null)
        {
            foreach (var prop in catalog.Data)
            {
                string propName = prop.Name.ToString();
                if (propName == "Category" && prop is ObjectPropertyData cp)
                {
                    hasCategory = true;
                    (categoryPath, categoryName) = ResolveObjectRef(itemAsset, cp.Value.Index);
                }
                else if (propName == "CategorySequenceNumber" && prop is IntPropertyData cs)
                {
                    hasCategorySeq = true;
                    categorySeq = cs.Value;
                }
                else if (propName == "VariationSequenceNumber" && prop is IntPropertyData vs)
                {
                    hasVariationSeq = true;
                    variationSeq = vs.Value;
                }
                else if (propName == "UnlockCost" && prop is IntPropertyData uc)
                    unlockCost = uc.Value;
                else if (propName == "VariantType" && prop is EnumPropertyData vt
                         && vt.Value?.ToString().EndsWith("::Engineer") == true)
                    variantSide = "right";
                else if (propName == "bIsCreativeModeOnly" && prop is BoolPropertyData co)
                    creativeOnly = co.Value;
                else if (propName == "CatalogMesh" && prop is ObjectPropertyData cm)
                {
                    hasMesh = true;
                    (meshPath, meshName) = ResolveObjectRef(itemAsset, cm.Value.Index);
                }
                else if (propName == "BaseItemType" && prop is ObjectPropertyData bi)
                {
                    hasBaseItem = bi.Value.Index != 0;
                    (baseItemPath, baseItemName) = ResolveObjectRef(itemAsset, bi.Value.Index);
                }
            }
        }

        if (!hasName && !hasDescription && !hasIcon && catalog == null)
            continue;

        scanItems.Add(new
        {
            file = Path.GetFullPath(file),
            name = Path.GetFileNameWithoutExtension(file),
            display_name = nameText,
            name_text = nameText,
            description_text = descriptionText,
            has_name = hasName,
            has_description = hasDescription,
            has_icon = hasIcon,
            icon_path = iconPath,
            icon_name = iconName,
            has_square = hasSquare,
            square_background = square,
            has_catalog = catalog != null,
            has_category = hasCategory,
            category = categoryPath,
            category_name = categoryName,
            has_category_sequence = hasCategorySeq,
            category_sequence = categorySeq,
            has_variation_sequence = hasVariationSeq,
            variation_sequence = variationSeq,
            unlock_cost = unlockCost,
            creative_only = creativeOnly,
            variant_side = variantSide,
            has_catalog_mesh = hasMesh,
            catalog_mesh = meshPath,
            catalog_mesh_name = meshName,
            has_base_item = hasBaseItem,
            base_item = baseItemPath,
            base_item_name = baseItemName,
            class_name = className,
            pickup_actor = pickupActorPath,
            pickup_actor_name = pickupActorName,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { items = scanItems }));
    return 0;
}

if (command == "category-scan")
{
    if (!Directory.Exists(path))
    {
        Console.Error.WriteLine($"Not a directory: {path}");
        return 1;
    }
    var categoryDir = Path.Combine(path, "Items", "ItemTypes", "CatalogCategories");
    var categories = new List<object>();
    var categoryCache = new Dictionary<string, FStringTable?>();
    if (Directory.Exists(categoryDir))
    {
        foreach (var file in Directory.EnumerateFiles(categoryDir, "*.uasset")
                     .OrderBy(f => f, StringComparer.OrdinalIgnoreCase))
        {
            UAsset categoryAsset;
            try { categoryAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
            catch { continue; }
            string label = "";
            foreach (var exp in categoryAsset.Exports.OfType<NormalExport>())
            {
                if (exp.Data == null) continue;
                foreach (var prop in exp.Data)
                {
                    if (prop.Name.ToString() != "CategoryName"
                        || prop is not TextPropertyData tp) continue;
                    label = ResolveTextProperty(tp, path, categoryCache);
                    break;
                }
                if (label.Length > 0) break;
            }
            string stem = Path.GetFileNameWithoutExtension(file);
            categories.Add(new
            {
                name = stem,
                label = label.Length > 0 ? label : stem,
                path = "/Game/Items/ItemTypes/CatalogCategories/" + stem + "/" + stem,
            });
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { categories }));
    return 0;
}

if (command != "plants" && command != "generators"
    && command != "power-scan" && command != "research-scan"
    && command != "catalog-scan" && command != "audit-assets" && command != "link-assets"
    && command != "resave-assets"
    && !File.Exists(path))
{
    Console.Error.WriteLine($"Not found: {path}");
    return 1;
}

if (command == "generators")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade generators <content-root>");
        return 2;
    }
    string contentRoot = path;
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Not a directory: {contentRoot}");
        return 1;
    }
    string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
    var fuelFiles = new List<string>();
    foreach (var dir in new[] { "Components_Small", "Components_Medium", "Components_Large", "Components_XL" })
    {
        string full = Path.Combine(contentRoot, dir);
        if (Directory.Exists(full))
            fuelFiles.AddRange(Directory.EnumerateFiles(full, "*_FuelTypes.uasset", SearchOption.TopDirectoryOnly));
    }
    var generators = new List<object>();
    foreach (var fuelFile in fuelFiles.OrderBy(f => f, StringComparer.OrdinalIgnoreCase))
    {
        string componentFile = Path.Combine(
            Path.GetDirectoryName(fuelFile) ?? "",
            Path.GetFileName(fuelFile).Replace("_FuelTypes.uasset", ".uasset"));
        if (!File.Exists(componentFile))
            continue;
        UAsset fuelAsset;
        UAsset componentAsset;
        try
        {
            fuelAsset = new UAsset(fuelFile, EngineVersion.VER_UE4_27);
            componentAsset = new UAsset(componentFile, EngineVersion.VER_UE4_27);
        }
        catch { continue; }

        float? power = null;
        foreach (var exp in componentAsset.Exports.OfType<NormalExport>())
        {
            if (exp.Data == null) continue;
            foreach (var prop in exp.Data)
            {
                if (prop is not FloatPropertyData fp) continue;
                if (fp.Name.ToString() == "Power Output")
                {
                    power = fp.Value;
                    break;
                }
                if (power == null && fp.Name.ToString() == "NetPowerOutput")
                    power = fp.Value;
            }
            if (power != null) break;
        }

        var fuelItems = new List<object>();
        foreach (var exp in fuelAsset.Exports.OfType<NormalExport>())
        {
            if (exp.Data == null) continue;
            foreach (var prop in exp.Data)
            {
                if (prop is not ArrayPropertyData arr || prop.Name.ToString() != "ItemTypes")
                    continue;
                foreach (var el in arr.Value.OfType<ObjectPropertyData>())
                {
                    fuelItems.Add(new
                    {
                        item_ref = el.Value.Index,
                        item_name = ImportName(fuelAsset, el.Value.Index),
                        item_path = ImportPackagePath(fuelAsset, el.Value.Index),
                    });
                }
            }
        }

        generators.Add(new
        {
            name = Path.GetFileName(componentFile).Replace(".uasset", ""),
            file = Path.GetFullPath(componentFile),
            rel = Path.GetRelativePath(gameRoot, componentFile).Replace('\\', '/'),
            fuel_file = Path.GetFullPath(fuelFile),
            fuel_rel = Path.GetRelativePath(gameRoot, fuelFile).Replace('\\', '/'),
            power_output = power,
            fuel_items = fuelItems,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = contentRoot, generators }));
    return 0;
}

if (command == "plants")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade plants <content-root>");
        return 2;
    }
    string contentRoot = path;
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Not a directory: {contentRoot}");
        return 1;
    }
    string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
    var plantFiles = new List<string>();
    string seedsDir = Path.Combine(contentRoot, "Decorators", "Hazards", "Seeds");
    string poiDir = Path.Combine(contentRoot, "Decorators", "Hazards", "Harmless");
    if (Directory.Exists(seedsDir))
        plantFiles.AddRange(Directory.EnumerateFiles(seedsDir, "Seed_Tappable_*.uasset", SearchOption.TopDirectoryOnly));
    if (Directory.Exists(poiDir))
        plantFiles.AddRange(Directory.EnumerateFiles(poiDir, "TappablePOI_*.uasset", SearchOption.TopDirectoryOnly));
    var plants = new List<object>();
    foreach (var file in plantFiles.OrderBy(f => f, StringComparer.OrdinalIgnoreCase))
    {
        UAsset plantAsset;
        try { plantAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }
        float? growth = null;
        float? production = null;
        var drops = new List<object>();
        var seedCounts = new List<object>();
        foreach (var exp in plantAsset.Exports.OfType<NormalExport>())
        {
            if (exp.Data == null) continue;
            foreach (var prop in exp.Data)
            {
                if (prop is FloatPropertyData gf && gf.Name.ToString() == "Growth Rate")
                    growth = gf.Value;
                else if (prop is FloatPropertyData pf && pf.Name.ToString() == "ResourceProductionRate")
                    production = pf.Value;
                else if (prop is MapPropertyData dm && dm.Name.ToString() == "ResourcesToDrop")
                {
                    foreach (var kv in dm.Value)
                    {
                        string stage = kv.Key is EnumPropertyData e ? e.Value.ToString() : "";
                        var items = new List<object>();
                        if (kv.Value is StructPropertyData sv)
                        {
                            foreach (var field in sv.Value)
                            {
                                if (field is not ArrayPropertyData arr) continue;
                                foreach (var el in arr.Value.OfType<StructPropertyData>())
                                {
                                    int itemRef = 0;
                                    float chance = 0;
                                    foreach (var p in el.Value)
                                    {
                                        if (p.Name.ToString() == "ItemToDrop" && p is ObjectPropertyData op)
                                            itemRef = op.Value.Index;
                                        else if (p.Name.ToString() == "DropChance" && p is FloatPropertyData fc)
                                            chance = fc.Value;
                                    }
                                    items.Add(new
                                    {
                                        item_ref = itemRef,
                                        item_name = ImportName(plantAsset, itemRef),
                                        item_path = ImportPackagePath(plantAsset, itemRef),
                                        chance,
                                    });
                                }
                            }
                        }
                        drops.Add(new { stage, items });
                    }
                }
                else if (prop is MapPropertyData sm && sm.Name.ToString() == "SeedDropCount")
                {
                    foreach (var kv in sm.Value)
                    {
                        string stage = kv.Key is EnumPropertyData e ? e.Value.ToString() : "";
                        int count = kv.Value is IntPropertyData ic ? ic.Value : 0;
                        seedCounts.Add(new { stage, count });
                    }
                }
            }
        }
        plants.Add(new
        {
            file = Path.GetFullPath(file),
            rel = Path.GetRelativePath(gameRoot, file).Replace('\\', '/'),
            name = Path.GetFileNameWithoutExtension(file),
            growth_rate = growth,
            production_rate = production,
            drops,
            seed_drop_count = seedCounts,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = contentRoot, plants }));
    return 0;
}

if (command == "station-outputs")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade station-outputs <item-list.uasset>");
        return 2;
    }
    UAsset listAsset;
    try { listAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var items = new List<object>();
    foreach (var exp in listAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is not ArrayPropertyData arr || prop.Name.ToString() != "ItemTypes") continue;
            foreach (var el in arr.Value.OfType<ObjectPropertyData>())
            {
                items.Add(new
                {
                    item_ref = el.Value.Index,
                    item_name = ImportName(listAsset, el.Value.Index),
                    item_path = ImportPackagePath(listAsset, el.Value.Index),
                });
            }
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, items }));
    return 0;
}

if (command == "object-array-set")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade object-array-set <file.uasset> <ArrayProp> <paths.json>");
        return 2;
    }
    string arrayProp = args[2];
    var desired = new List<string>();
    try
    {
        using var adoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[3]));
        if (adoc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
        {
            Console.Error.WriteLine("Paths JSON must be an array of object paths.");
            return 2;
        }
        foreach (var el in adoc.RootElement.EnumerateArray())
        {
            string s = el.GetString() ?? "";
            if (s.Length > 0) desired.Add(s);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad paths JSON: {ex.Message}");
        return 2;
    }
    UAsset arrayAsset;
    try { arrayAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    ArrayPropertyData? target = null;
    foreach (var exp in arrayAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ArrayPropertyData arr && arr.Name.ToString() == arrayProp)
            {
                target = arr;
                break;
            }
        }
        if (target != null) break;
    }
    if (target == null)
    {
        Console.Error.WriteLine($"No {arrayProp} array found.");
        return 4;
    }
    ObjectPropertyData? template = target.Value.OfType<ObjectPropertyData>().FirstOrDefault();
    var rows = new List<PropertyData>();
    foreach (var objectPath in desired)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2) continue;
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        string className = objName.EndsWith("_C", StringComparison.Ordinal)
            ? objName : objName + "_C";
        FPackageIndex packageRef = new FPackageIndex(0);
        bool havePackage = false;
        for (int i = 0; i < arrayAsset.Imports.Count; i++)
        {
            var imp = arrayAsset.Imports[i];
            if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkgPath)
            {
                packageRef = new FPackageIndex(-i - 1);
                havePackage = true;
                break;
            }
        }
        if (!havePackage)
            packageRef = arrayAsset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkgPath, false, arrayAsset));
        FPackageIndex classRef = new FPackageIndex(0);
        bool haveClass = false;
        for (int i = 0; i < arrayAsset.Imports.Count; i++)
        {
            var imp = arrayAsset.Imports[i];
            if (imp.ObjectName.ToString() == className
                && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                && imp.OuterIndex.Index == packageRef.Index)
            {
                classRef = new FPackageIndex(-i - 1);
                haveClass = true;
                break;
            }
        }
        if (!haveClass)
            classRef = arrayAsset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, className, false, arrayAsset));
        var item = template != null
            ? (ObjectPropertyData)template.Clone()
            : new ObjectPropertyData(target.Name);
        item.Value = classRef;
        rows.Add(item);
    }
    target.Value = rows.ToArray();
    try { SaveAsset(arrayAsset, path); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, prop = arrayProp, count = rows.Count,
    }));
    return 0;
}

if (command == "scrap-table")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade scrap-table <ScrapConversionTable.uasset>");
        return 2;
    }
    UAsset scrapAsset;
    try { scrapAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var map = FindMapNamed(scrapAsset, "ScrapConversionTable");
    if (map == null)
    {
        Console.Error.WriteLine("No ScrapConversionTable map found.");
        return 4;
    }
    var items = new List<object>();
    foreach (var kv in map.Value)
    {
        if (kv.Key is not ObjectPropertyData key || kv.Value is not FloatPropertyData value)
            continue;
        string name = ImportName(scrapAsset, key.Value.Index);
        if (name.StartsWith("Default__", StringComparison.Ordinal))
            name = name["Default__".Length..];
        items.Add(new
        {
            item_ref = key.Value.Index,
            item_name = name,
            item_path = ImportPackagePath(scrapAsset, key.Value.Index),
            value = value.Value,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, items }));
    return 0;
}

if (command == "link-assets")
{
    // Repairs files that don't list everything they use.
    var linked = new List<string>();
    foreach (var file in Directory.EnumerateFiles(Path.GetFullPath(args[1]),
        "*.uasset", SearchOption.AllDirectories).ToList())
    {
        try
        {
            var linkAsset = new UAsset(file, EngineVersion.VER_UE4_27);
            if (!linkAsset.VerifyBinaryEquality()) continue;
            if (!LinkUsedImports(linkAsset)) continue;
            linkAsset.Write(file);
            linked.Add(file);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"{file}: {ex.Message}");
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { linked }));
    return 0;
}

// Saves every asset in a folder again. What a file uses is saved before it.
if (command == "resave-assets")
{
    string root = Path.GetFullPath(args[1]);
    var loaded = new Dictionary<string, (string File, UAsset Asset)>(
        StringComparer.OrdinalIgnoreCase);
    var saved = new List<string>();
    var failed = new List<object>();
    string Short(string file)
        => Path.GetRelativePath(root, file).Replace('\\', '/');
    foreach (var file in Directory.EnumerateFiles(root, "*.uasset",
        SearchOption.AllDirectories).OrderBy(f => f, StringComparer.Ordinal))
    {
        try
        {
            var found = new UAsset(file, EngineVersion.VER_UE4_27);
            // Saving a file that isn't fully understood would damage it.
            if (!found.VerifyBinaryEquality())
                throw new InvalidDataException(
                    "AOY can't read all of it, so it was left as it is.");
            loaded["/Game/" + Path.ChangeExtension(Short(file), null)]
                = (file, found);
        }
        catch (Exception ex)
        {
            failed.Add(new { file = Short(file), error = ex.Message });
        }
    }
    var visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    void Save(string package)
    {
        if (!loaded.TryGetValue(package, out var entry)
            || !visited.Add(package)) return;
        foreach (var used in entry.Asset.Imports
            .Where(i => i.ClassName?.ToString() == "Package")
            .Select(i => i.ObjectName.ToString()).ToList())
            Save(used);
        try
        {
            SaveAsset(entry.Asset, entry.File);
            saved.Add(Short(entry.File));
        }
        catch (Exception ex)
        {
            failed.Add(new { file = Short(entry.File), error = ex.Message });
        }
    }
    foreach (var package in loaded.Keys.ToList()) Save(package);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(
        new { saved, failed }));
    return 0;
}

if (command == "audit-assets")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade audit-assets <content-root>");
        return 2;
    }
    string contentRoot = Path.GetFullPath(args[1]);
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Content folder not found: {contentRoot}");
        return 2;
    }
    var files = Directory.EnumerateFiles(contentRoot, "*.uasset",
        SearchOption.AllDirectories)
        .OrderBy(f => f, StringComparer.OrdinalIgnoreCase).ToList();
    var failures = new List<object>();
    var valueIssues = new List<object>();
    foreach (var file in files)
    {
        string rel = Path.GetRelativePath(contentRoot, file).Replace('\\', '/');
        UAsset auditAsset;
        try
        {
            auditAsset = new UAsset(file, EngineVersion.VER_UE4_27);
            _ = auditAsset.Exports.Count;
        }
        catch (Exception ex)
        {
            failures.Add(new { rel, error = $"{ex.GetType().Name}: {ex.Message}" });
            continue;
        }
        void CheckNumber(string propName, double number)
        {
            if (double.IsNaN(number) || double.IsInfinity(number))
            {
                valueIssues.Add(new { rel, prop = propName, value = number,
                    message = $"{propName} is not a finite number." });
                return;
            }
            if (propName == "Capacity" && number <= 0)
                valueIssues.Add(new { rel, prop = propName, value = number,
                    message = "Capacity must be greater than zero." });
            else if (propName == "Chance" && (number < 0 || number > 1))
                valueIssues.Add(new { rel, prop = propName, value = number,
                    message = "Chance must be between 0 and 1." });
            else if ((propName is "UnlockCost" or "TotalPointsPerInstance"
                or "TotalResearchSecondsPerInstance" or "PowerOutput"
                or "MaxPowerOutput" or "MinPowerOutput" or "Count")
                && number < 0)
                valueIssues.Add(new { rel, prop = propName, value = number,
                    message = $"{propName} cannot be negative." });
        }
        void Walk(PropertyData prop, string context)
        {
            switch (prop)
            {
                case FloatPropertyData f:
                    CheckNumber(prop.Name.ToString(), f.Value);
                    break;
                case IntPropertyData i:
                    CheckNumber(prop.Name.ToString(), i.Value);
                    break;
                case StructPropertyData s:
                    foreach (var child in s.Value)
                        Walk(child, context + "." + prop.Name);
                    break;
                case ArrayPropertyData a:
                    foreach (var child in a.Value)
                        Walk(child, context + "." + prop.Name);
                    break;
                case MapPropertyData m:
                    foreach (var kv in m.Value)
                    {
                        if (prop.Name.ToString() == "ScrapConversionTable"
                            && kv.Value is FloatPropertyData scrapValue
                            && (scrapValue.Value < 0 || float.IsNaN(scrapValue.Value)))
                        {
                            valueIssues.Add(new { rel, prop = prop.Name.ToString(),
                                value = scrapValue.Value,
                                message = "Scrap values cannot be negative." });
                        }
                        Walk(kv.Key, context + "." + prop.Name);
                        Walk(kv.Value, context + "." + prop.Name);
                    }
                    break;
            }
        }
        foreach (var export in auditAsset.Exports)
        {
            if (export is FunctionExport function
                && (function.Extras?.Length ?? 0) < FunctionTailSize)
                valueIssues.Add(new { rel, prop = "Logic", value = 0,
                    message = "This item's logic was saved by an older AOY and "
                        + "crashes the game. Press Edit > Rebuild All." });
            if (export.ClassIndex.IsImport()
                && export.ClassIndex.ToImport(auditAsset).ObjectName.ToString()
                    == "StaticMeshComponent"
                && ((export as NormalExport)?.Extras?.Length ?? 0) < ModelTailSize)
                valueIssues.Add(new { rel, prop = "Model", value = 0,
                    message = "This item's model was saved by an older AOY and "
                        + "crashes the game. Press Edit > Rebuild All." });
            if (export is NormalExport walk && walk.Data?.Count == 0
                && walk.ClassIndex.IsImport()
                && walk.ClassIndex.ToImport(auditAsset).ObjectName.ToString()
                    == "NavCollision"
                && (walk.Extras?.Length ?? 0) != WalkingPathTailSize)
                valueIssues.Add(new { rel, prop = "Model", value = 0,
                    message = "This model holds walking-path data that "
                        + "crashes the game. Press Edit > Rebuild All." });
            if (export is NormalExport normal && normal.Data != null)
            {
                foreach (var prop in normal.Data)
                    Walk(prop, export.ObjectName.ToString());
            }
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        assets = files.Count,
        failures,
        value_issues = valueIssues,
    }));
    return 0;
}

if (command == "recipe-batch")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade recipe-batch <requests.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(path));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read recipe requests: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Recipe requests must be a JSON array.");
        return 2;
    }
    var assetCache = new Dictionary<string, UAsset?>(StringComparer.OrdinalIgnoreCase);
    var results = new List<object>();
    foreach (var request in doc.RootElement.EnumerateArray())
    {
        string file = request.TryGetProperty("file", out var fileEl)
            ? (fileEl.GetString() ?? "") : "";
        string exportRequest = request.TryGetProperty("export", out var exportEl)
            ? (exportEl.GetString() ?? "") : "";
        string key = request.TryGetProperty("key", out var keyEl)
            ? (keyEl.GetString() ?? "") : (file + "|" + exportRequest);
        if (file.Length == 0)
        {
            results.Add(new { key, error = "missing file" });
            continue;
        }
        string full = Path.GetFullPath(file);
        if (!assetCache.TryGetValue(full, out var itemAsset))
        {
            try { itemAsset = new UAsset(full, EngineVersion.VER_UE4_27); }
            catch { itemAsset = null; }
            assetCache[full] = itemAsset;
        }
        if (itemAsset == null)
        {
            results.Add(new { key, error = "load failed" });
            continue;
        }
        NormalExport? target = FindCdoExport(itemAsset, exportRequest);
        if (target?.Data == null)
        {
            results.Add(new { key, error = "export not found" });
            continue;
        }
        string exportName = target.ObjectName.ToString();
        string recipeProp = RecipePropertyName(itemAsset, exportName);
        StructPropertyData? recipe = target.Data
            .OfType<StructPropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == recipeProp);
        if (recipe == null && recipeProp != "ConstructionRecipe")
        {
            recipe = target.Data.OfType<StructPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "ConstructionRecipe");
        }
        if (recipe == null)
        {
            results.Add(new { key, error = "no recipe" });
            continue;
        }
        var ingredients = new List<object>();
        foreach (var inner in recipe.Value)
        {
            if (inner is not ArrayPropertyData ingArray
                || inner.Name.ToString() != "Ingredients") continue;
            for (int i = 0; i < ingArray.Value.Length; i++)
            {
                if (ingArray.Value[i] is not StructPropertyData ing) continue;
                int refv = 0;
                float cnt = 0;
                foreach (var p in ing.Value)
                {
                    if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData io)
                        refv = io.Value.Index;
                    else if (p.Name.ToString() == "Count" && p is FloatPropertyData fc)
                        cnt = fc.Value;
                }
                ingredients.Add(new
                {
                    index = i,
                    item_ref = refv,
                    item_name = ImportName(itemAsset, refv),
                    item_path = ImportPackagePath(itemAsset, refv),
                    count = cnt,
                });
            }
        }
        results.Add(new { key, ingredients });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { results }));
    return 0;
}

if (command == "soil-table")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade soil-table <SoilConversionTable.uasset>");
        return 2;
    }
    UAsset soilAsset;
    try { soilAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var rows = new List<object>();
    foreach (var exp in soilAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is not ArrayPropertyData arr || arr.Name.ToString() != "SoilConversions")
                continue;
            foreach (var el in arr.Value.OfType<StructPropertyData>())
            {
                int itemRef = 0;
                int ratio = 0;
                foreach (var field in el.Value)
                {
                    if (field.Name.ToString() == "OutputItemType"
                        && field is ObjectPropertyData op)
                        itemRef = op.Value.Index;
                    else if (field.Name.ToString() == "OutputRatio"
                             && field is IntPropertyData ip)
                        ratio = ip.Value;
                }
                rows.Add(new
                {
                    item_ref = itemRef,
                    item_name = ImportName(soilAsset, itemRef),
                    item_path = ImportPackagePath(soilAsset, itemRef),
                    ratio,
                });
            }
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, rows }));
    return 0;
}

if (command == "soil-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade soil-set <SoilConversionTable.uasset> <rows.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try { doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2])); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read rows: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Rows must be a JSON array of { path, ratio }.");
        return 2;
    }
    UAsset soilAsset;
    try { soilAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    ArrayPropertyData? soilArr = null;
    foreach (var exp in soilAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ArrayPropertyData arr && arr.Name.ToString() == "SoilConversions")
            {
                soilArr = arr;
                break;
            }
        }
        if (soilArr != null) break;
    }
    if (soilArr == null)
    {
        Console.Error.WriteLine("No SoilConversions array found.");
        return 4;
    }
    StructPropertyData? template = soilArr.Value.OfType<StructPropertyData>().FirstOrDefault();
    var built = new List<PropertyData>();
    foreach (var rowEl in doc.RootElement.EnumerateArray())
    {
        string objectPath = rowEl.TryGetProperty("path", out var pv)
            ? (pv.GetString() ?? "") : "";
        int ratio = rowEl.TryGetProperty("ratio", out var rv)
            ? rv.GetInt32() : 1;
        if (objectPath.Length == 0) continue;
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2) continue;
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        string className = objName.EndsWith("_C", StringComparison.Ordinal)
            ? objName : objName + "_C";
        FPackageIndex packageRef = new FPackageIndex(0);
        bool havePackage = false;
        for (int i = 0; i < soilAsset.Imports.Count; i++)
        {
            var imp = soilAsset.Imports[i];
            if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkgPath)
            {
                packageRef = new FPackageIndex(-i - 1);
                havePackage = true;
                break;
            }
        }
        if (!havePackage)
            packageRef = soilAsset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkgPath, false, soilAsset));
        FPackageIndex classRef = new FPackageIndex(0);
        bool haveClass = false;
        for (int i = 0; i < soilAsset.Imports.Count; i++)
        {
            var imp = soilAsset.Imports[i];
            if (imp.ObjectName.ToString() == className
                && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                && imp.OuterIndex.Index == packageRef.Index)
            {
                classRef = new FPackageIndex(-i - 1);
                haveClass = true;
                break;
            }
        }
        if (!haveClass)
            classRef = soilAsset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, className, false, soilAsset));
        StructPropertyData rowStruct;
        if (template != null)
        {
            rowStruct = (StructPropertyData)template.Clone();
            rowStruct.Name = template.Name;
            rowStruct.StructType = template.StructType;
            foreach (var field in rowStruct.Value)
            {
                if (field.Name.ToString() == "OutputItemType"
                    && field is ObjectPropertyData op)
                    op.Value = classRef;
                else if (field.Name.ToString() == "OutputRatio"
                         && field is IntPropertyData ip)
                    ip.Value = ratio;
            }
        }
        else
        {
            rowStruct = new StructPropertyData(
                new FName(soilAsset, "SoilConversions"),
                new FName(soilAsset, "SoilConversion"));
            rowStruct.Value.Add(new ObjectPropertyData(
                new FName(soilAsset, "OutputItemType")) { Value = classRef });
            rowStruct.Value.Add(new IntPropertyData(
                new FName(soilAsset, "OutputRatio")) { Value = ratio });
        }
        built.Add(rowStruct);
    }
    soilArr.Value = built.ToArray();
    try { SaveAsset(soilAsset, path); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, count = built.Count,
    }));
    return 0;
}

if (command == "atmosphere-get")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade atmosphere-get <planet.uasset>");
        return 2;
    }
    UAsset planetAsset;
    try { planetAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var resources = new List<object>();
    foreach (var exp in planetAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is not ArrayPropertyData arr
                || arr.Name.ToString() != "AtmosphericResources") continue;
            foreach (var el in arr.Value.OfType<StructPropertyData>())
            {
                int itemRef = 0;
                float density = 0;
                foreach (var field in el.Value)
                {
                    if (field.Name.ToString() == "ResourceItemType"
                        && field is ObjectPropertyData op)
                        itemRef = op.Value.Index;
                    else if (field.Name.ToString() == "Density"
                             && field is FloatPropertyData fp)
                        density = fp.Value;
                }
                resources.Add(new
                {
                    item_ref = itemRef,
                    item_name = ImportName(planetAsset, itemRef),
                    item_path = ImportObjectPath(planetAsset, itemRef),
                    density,
                });
            }
            break;
        }
        if (resources.Count > 0) break;
    }
    if (resources.Count == 0)
    {
        Console.Error.WriteLine("No AtmosphericResources array found.");
        return 4;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, resources,
    }));
    return 0;
}

if (command == "atmosphere-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade atmosphere-set <planet.uasset> <rows.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try { doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2])); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read rows: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Rows must be a JSON array of { path, density }.");
        return 2;
    }
    UAsset planetAsset;
    try { planetAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    ArrayPropertyData? airArr = null;
    foreach (var exp in planetAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ArrayPropertyData arr
                && arr.Name.ToString() == "AtmosphericResources")
            {
                airArr = arr;
                break;
            }
        }
        if (airArr != null) break;
    }
    if (airArr == null)
    {
        Console.Error.WriteLine("No AtmosphericResources array found.");
        return 4;
    }
    FPackageIndex ResolveGasImport(string objectPath)
    {
        string trimmed = objectPath.TrimEnd('/');
        string leaf = trimmed.Split('/', StringSplitOptions.RemoveEmptyEntries).LastOrDefault() ?? "";
        for (int i = 0; i < planetAsset.Imports.Count; i++)
        {
            var imp = planetAsset.Imports[i];
            if (imp.ClassName?.ToString() == "Package") continue;
            int r = -i - 1;
            string full = ImportObjectPath(planetAsset, r);
            string pkg = ImportPackagePath(planetAsset, r);
            if (full == trimmed || pkg == trimmed
                || PackagePath(trimmed) == pkg && ImportName(planetAsset, r) == leaf)
                return new FPackageIndex(r);
        }
        var bits = trimmed.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException("Gas path must include a package and an item name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : trimmed;
        FPackageIndex packageRef = new FPackageIndex(0);
        bool havePackage = false;
        for (int i = 0; i < planetAsset.Imports.Count; i++)
        {
            var imp = planetAsset.Imports[i];
            if (imp.ClassName?.ToString() == "Package"
                && imp.ObjectName.ToString() == pkgPath)
            {
                packageRef = new FPackageIndex(-i - 1);
                havePackage = true;
                break;
            }
        }
        if (!havePackage)
            packageRef = planetAsset.AddImport(new Import("/Script/CoreUObject",
                "Package", new FPackageIndex(0), pkgPath, false, planetAsset));
        for (int i = 0; i < planetAsset.Imports.Count; i++)
        {
            var imp = planetAsset.Imports[i];
            if (imp.ObjectName.ToString() == objName
                && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                && imp.OuterIndex.Index == packageRef.Index)
                return new FPackageIndex(-i - 1);
        }
        return planetAsset.AddImport(new Import("/Script/Engine",
            "BlueprintGeneratedClass", packageRef, objName, false, planetAsset));
    }
    StructPropertyData? template = null;
    foreach (var el in airArr.Value)
        if (el is StructPropertyData st) { template = st; break; }
    var built = new List<PropertyData>();
    try
    {
        foreach (var rowEl in doc.RootElement.EnumerateArray())
        {
            string objectPath = rowEl.TryGetProperty("path", out var pv)
                ? (pv.GetString() ?? "") : "";
            double density = rowEl.TryGetProperty("density", out var dv)
                ? dv.GetDouble() : 0.0;
            if (objectPath.Length == 0) continue;
            FPackageIndex gasRef = ResolveGasImport(objectPath);
            StructPropertyData rowStruct;
            if (template != null)
            {
                rowStruct = (StructPropertyData)template.Clone();
                rowStruct.Name = template.Name;
                rowStruct.StructType = template.StructType;
                foreach (var field in rowStruct.Value)
                {
                    if (field.Name.ToString() == "ResourceItemType"
                        && field is ObjectPropertyData op)
                        op.Value = gasRef;
                    else if (field.Name.ToString() == "Density"
                             && field is FloatPropertyData fp)
                        fp.Value = (float)density;
                }
            }
            else
            {
                rowStruct = new StructPropertyData(
                    new FName(planetAsset, "AtmosphericResources"),
                    new FName(planetAsset, "AtmosphericResource"));
                rowStruct.Value.Add(new ObjectPropertyData(
                    new FName(planetAsset, "ResourceItemType")) { Value = gasRef });
                rowStruct.Value.Add(new FloatPropertyData(
                    new FName(planetAsset, "Density")) { Value = (float)density });
            }
            built.Add(rowStruct);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad row: {ex.Message}");
        return 2;
    }
    if (built.Count == 0)
    {
        Console.Error.WriteLine("No gas rows were given.");
        return 2;
    }
    airArr.Value = built.ToArray();
    try { SaveAsset(planetAsset, path); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, count = built.Count,
    }));
    return 0;
}

if (command == "power-scan")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade power-scan <content-root>");
        return 2;
    }
    string contentRoot = path;
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Not a directory: {contentRoot}");
        return 1;
    }
    string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
    var rels = new[]
    {
        "Components_Small/Solar_Small.uasset",
        "Components_Medium/Solar_Medium.uasset",
        "Components_Large/Solar_Large_BP.uasset",
        "Components_Small/Solar_Array_T4.uasset",
        "Components_Small/Small_Wind.uasset",
        "Components_Medium/Wind_Medium.uasset",
        "Components_Large/Wind_Large_BP.uasset",
        "Components_XL/Wind_XL_BP.uasset",
        "Components_Medium/RTG_Base.uasset",
        "Components_Small/RTG_T1_BP.uasset",
        "Components_Small/Battery.uasset",
        "Components_Medium/Battery_Medium.uasset",
        "Components_Medium/Battery_Large_BP.uasset",
    };
    var wanted = new HashSet<string>(StringComparer.Ordinal)
    {
        "MinPowerOutput", "MaxPowerOutput", "NetPowerOutput",
        "StorageCapacity", "ChargeRate", "DischargeRate",
    };
    var devices = new List<object>();
    foreach (var rel in rels)
    {
        string file = Path.Combine(contentRoot, rel.Replace('/', Path.DirectorySeparatorChar));
        if (!File.Exists(file)) continue;
        UAsset deviceAsset;
        try { deviceAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
        catch { continue; }
        var fields = new Dictionary<string, float>();
        foreach (var exp in deviceAsset.Exports.OfType<NormalExport>())
        {
            if (exp.Data == null) continue;
            foreach (var prop in exp.Data)
            {
                if (prop is FloatPropertyData fp && wanted.Contains(fp.Name.ToString()))
                    fields[fp.Name.ToString()] = fp.Value;
            }
        }
        if (fields.Count == 0) continue;
        devices.Add(new
        {
            file = Path.GetFullPath(file),
            rel = Path.GetRelativePath(gameRoot, file).Replace('\\', '/'),
            name = Path.GetFileNameWithoutExtension(file),
            fields,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = contentRoot, devices }));
    return 0;
}

if (command == "research-scan")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade research-scan <content-root>");
        return 2;
    }
    string contentRoot = path;
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Not a directory: {contentRoot}");
        return 1;
    }
    string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
    string baseDir = Path.Combine(contentRoot, "Items", "ItemTypes");
    var items = new List<object>();
    if (Directory.Exists(baseDir))
    {
        foreach (var file in Directory.EnumerateFiles(baseDir, "*.uasset", SearchOption.AllDirectories)
                     .OrderBy(f => f, StringComparer.OrdinalIgnoreCase))
        {
            UAsset itemAsset;
            try { itemAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
            catch { continue; }
            float? points = null;
            float? seconds = null;
            foreach (var exp in itemAsset.Exports.OfType<NormalExport>())
            {
                if (exp.Data == null) continue;
                foreach (var prop in exp.Data)
                {
                    if (prop is not FloatPropertyData fp) continue;
                    if (fp.Name.ToString() == "TotalPointsPerInstance") points = fp.Value;
                    else if (fp.Name.ToString() == "TotalResearchSecondsPerInstance") seconds = fp.Value;
                }
            }
            if (points == null) continue;
            items.Add(new
            {
                file = Path.GetFullPath(file),
                rel = Path.GetRelativePath(gameRoot, file).Replace('\\', '/'),
                name = Path.GetFileNameWithoutExtension(file),
                points = points.Value,
                seconds = seconds ?? 0f,
            });
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = contentRoot, items }));
    return 0;
}

if (command == "catalog-scan")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade catalog-scan <content-root>");
        return 2;
    }
    string contentRoot = path;
    if (!Directory.Exists(contentRoot))
    {
        Console.Error.WriteLine($"Not a directory: {contentRoot}");
        return 1;
    }
    string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
    string baseDir = Path.Combine(contentRoot, "Items", "ItemTypes");
    var items = new List<object>();
    if (Directory.Exists(baseDir))
    {
        foreach (var file in Directory.EnumerateFiles(baseDir, "*.uasset", SearchOption.AllDirectories)
                     .OrderBy(f => f, StringComparer.OrdinalIgnoreCase))
        {
            UAsset itemAsset;
            try { itemAsset = new UAsset(file, EngineVersion.VER_UE4_27); }
            catch { continue; }
            foreach (var exp in itemAsset.Exports.OfType<NormalExport>())
            {
                if (exp.Data == null) continue;
                IntPropertyData? cost = null;
                bool creativeOnly = false;
                foreach (var prop in exp.Data)
                {
                    if (prop is IntPropertyData ip && ip.Name.ToString() == "UnlockCost")
                        cost = ip;
                    else if (prop is BoolPropertyData bp
                             && bp.Name.ToString() == "bIsCreativeModeOnly")
                        creativeOnly = bp.Value;
                }
                if (cost == null) continue;
                items.Add(new
                {
                    file = Path.GetFullPath(file),
                    rel = Path.GetRelativePath(gameRoot, file).Replace('\\', '/'),
                    name = Path.GetFileNameWithoutExtension(file),
                    export = exp.ObjectName.ToString(),
                    cost = cost.Value,
                    creative_only = creativeOnly,
                });
            }
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { root = contentRoot, items }));
    return 0;
}

if (command == "numbers-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade numbers-set <file.uasset> <settings.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try { doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2])); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read settings: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Object)
    {
        Console.Error.WriteLine("Settings must be a JSON object of property name to number.");
        return 2;
    }
    var wanted = new Dictionary<string, double>(StringComparer.Ordinal);
    foreach (var prop in doc.RootElement.EnumerateObject())
    {
        if (prop.Value.ValueKind == System.Text.Json.JsonValueKind.Number)
            wanted[prop.Name] = prop.Value.GetDouble();
    }
    UAsset numberAsset;
    try { numberAsset = new UAsset(path, EngineVersion.VER_UE4_27); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    int changed = 0;
    foreach (var exp in numberAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (!wanted.TryGetValue(prop.Name.ToString(), out double value)) continue;
            if (prop is FloatPropertyData fp)
            {
                fp.Value = (float)value;
                changed++;
            }
            else if (prop is IntPropertyData ip)
            {
                ip.Value = (int)Math.Round(value);
                changed++;
            }
        }
    }
    if (changed == 0)
    {
        Console.Error.WriteLine("No matching number properties found.");
        return 4;
    }
    try
    {
        SaveAsset(numberAsset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, changed }));
    return 0;
}

if (command == "ensure-int-batch")
{
    if (args.Length < 2)
    {
        Console.Error.WriteLine("Usage: AOYTrade ensure-int-batch <ops.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(path));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read batch operations: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Batch operations must be a JSON array.");
        return 2;
    }
    var assets = new Dictionary<string, UAsset>(StringComparer.OrdinalIgnoreCase);
    int applied = 0;
    foreach (var op in doc.RootElement.EnumerateArray())
    {
        string file = Path.GetFullPath(op.GetProperty("file").GetString() ?? "");
        string exportName = op.GetProperty("export").GetString() ?? "";
        string propName = op.GetProperty("prop").GetString() ?? "";
        int intVal = op.GetProperty("value").GetInt32();
        if (!File.Exists(file))
        {
            Console.Error.WriteLine($"Not found: {file}");
            return 4;
        }
        if (!assets.TryGetValue(file, out var batchAsset))
        {
            batchAsset = new UAsset(file, EngineVersion.VER_UE4_27);
            assets[file] = batchAsset;
        }
        NormalExport? targetExport = null;
        foreach (var e in batchAsset.Exports)
        {
            if (e is not NormalExport candidate)
                continue;
            string candidateName = candidate.ObjectName.ToString();
            if (candidateName == exportName
                || (exportName == "*" && candidateName.StartsWith("ItemCatalogData", StringComparison.Ordinal)))
            {
                targetExport = candidate;
                break;
            }
        }
        if (targetExport?.Data == null)
        {
            Console.Error.WriteLine($"No such export: {exportName} in {file}");
            return 4;
        }
        IntPropertyData? existing = null;
        foreach (var prop in targetExport.Data)
        {
            if (prop is IntPropertyData ip && ip.Name.ToString() == propName)
            {
                existing = ip;
                break;
            }
        }
        if (existing != null)
        {
            existing.Value = intVal;
        }
        else
        {
            batchAsset.AddNameReference(new FString("IntProperty"));
            targetExport.Data.Add(new IntPropertyData(new FName(batchAsset, propName))
            {
                Value = intVal
            });
        }
        applied++;
    }
    try
    {
        foreach (var pair in assets)
            SaveAsset(pair.Value, pair.Key);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        applied,
        files = assets.Count,
    }));
    return 0;
}

if (command == "recipe-set")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade recipe-set <file.uasset> <ExportName> <ingredients.json>");
        return 2;
    }
    UAsset recipeAsset;
    try
    {
        recipeAsset = new UAsset(path, EngineVersion.VER_UE4_27);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    string exportName = args[2];
    var targetExport = FindCdoExport(recipeAsset, exportName);
    if (targetExport != null)
        exportName = targetExport.ObjectName.ToString();
    string recipeProp = RecipePropertyName(recipeAsset, exportName);
    var steps = ParsePath($"{exportName}.{recipeProp}.Ingredients");
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad export path: {args[2]}");
        return 2;
    }
    string? navError = null;
    var ingArr = Navigate(recipeAsset, steps, out navError) as ArrayPropertyData;
    if (ingArr == null && recipeProp != "ConstructionRecipe")
    {
        steps = ParsePath($"{exportName}.ConstructionRecipe.Ingredients");
        ingArr = steps == null ? null : Navigate(recipeAsset, steps, out navError) as ArrayPropertyData;
    }
    if (ingArr == null)
    {
        Console.Error.WriteLine(navError ?? $"No {recipeProp}.Ingredients array found.");
        return 4;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[3]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read ingredients: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Ingredients must be a JSON array.");
        return 2;
    }

    FPackageIndex EnsureImportLocal(string objectPath, bool itemClass = false)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException("Object path must include a package and object name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        if (itemClass && !objName.EndsWith("_C", StringComparison.Ordinal))
            objName += "_C";
        FPackageIndex EnsurePackage(string pkg)
        {
            for (int i = 0; i < recipeAsset.Imports.Count; i++)
            {
                var imp = recipeAsset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                    return new FPackageIndex(-i - 1);
            }
            return recipeAsset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkg, false, recipeAsset));
        }
        FPackageIndex EnsureClass(FPackageIndex packageRef, string name)
        {
            for (int i = 0; i < recipeAsset.Imports.Count; i++)
            {
                var imp = recipeAsset.Imports[i];
                if (imp.ObjectName.ToString() == name
                    && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                    && imp.OuterIndex.Index == packageRef.Index)
                    return new FPackageIndex(-i - 1);
            }
            return recipeAsset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, name, false, recipeAsset));
        }
        return EnsureClass(EnsurePackage(pkgPath), objName);
    }

    StructPropertyData? template = null;
    foreach (var el in ingArr.Value)
        if (el is StructPropertyData st) { template = st; break; }

    StructPropertyData MakeRow(int itemRef, float count)
    {
        StructPropertyData row;
        if (template != null)
        {
            row = (StructPropertyData)template.Clone();
            row.Name = template.Name;
            row.StructType = template.StructType;
            foreach (var p in row.Value)
            {
                if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData op)
                    op.Value = new FPackageIndex(itemRef);
                else if (p.Name.ToString() == "Count" && p is FloatPropertyData fp)
                    fp.Value = count;
            }
            return row;
        }
        row = new StructPropertyData(
            new FName(recipeAsset, "Ingredients"),
            new FName(recipeAsset, "ItemRecipeIngredient"));
        row.Value.Add(new ObjectPropertyData(new FName(recipeAsset, "ItemType"))
        {
            Value = new FPackageIndex(itemRef)
        });
        row.Value.Add(new FloatPropertyData(new FName(recipeAsset, "Count"))
        {
            Value = count
        });
        return row;
    }

    var rows = new List<PropertyData>();
    foreach (var entry in doc.RootElement.EnumerateArray())
    {
        int itemRef = 0;
        if (entry.TryGetProperty("item_ref", out var refEl)
            && refEl.ValueKind == System.Text.Json.JsonValueKind.Number)
            itemRef = refEl.GetInt32();
        string objectPath = entry.TryGetProperty("object_path", out var pathEl)
            ? (pathEl.GetString() ?? "") : "";
        if (itemRef == 0 && objectPath.Length > 0)
        {
            try
            {
                itemRef = EnsureImportLocal(objectPath, true).Index;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine($"Could not import {objectPath}: {ex.Message}");
                return 4;
            }
        }
        if (itemRef >= 0)
        {
            Console.Error.WriteLine("Ingredient item_ref must reference an import (negative).");
            return 4;
        }
        float count = entry.TryGetProperty("count", out var countEl)
            ? (float)countEl.GetDouble() : 1.0f;
        rows.Add(MakeRow(itemRef, count));
    }
    ingArr.Value = rows.ToArray();
    try
    {
        SaveAsset(recipeAsset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        export = args[2],
        ingredients = rows.Count,
    }));
    return 0;
}

UAsset asset;
try
{
    asset = new UAsset(path, EngineVersion.VER_UE4_27);
}
catch (Exception ex)
{
    Console.Error.WriteLine($"Load failed: {ex.GetType().Name}: {ex.Message}");
    return 1;
}

// Diagnostics for Blueprint function / class metadata.
if (command == "function-info")
{
    var fe = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == args[2]);
    if (fe == null)
    {
        Console.Error.WriteLine("No such function: " + args[2]);
        return 4;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        name = fe.ObjectName.ToString(),
        super = fe.SuperStruct?.Index ?? 0,
        flags = fe.FunctionFlags.ToString(),
        flagValue = (uint)fe.FunctionFlags,
        children = fe.Children?.Select(x => x.Index).ToArray(),
        loadedProps = fe.LoadedProperties?.Select(p => p.GetType().Name).ToArray(),
        data = fe.Data?.Select(p => p.Name.ToString()).ToArray(),
        bytes = fe.ScriptBytecode?.Length ?? 0,
        bytecodeSize = fe.ScriptBytecodeSize,
    }));
    return 0;
}

// Diagnostic: a function's local / parameter property details.
if (command == "func-debug")
{
    var fe = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == args[2]);
    if (fe == null)
    {
        Console.Error.WriteLine("No such function: " + args[2]);
        return 4;
    }
    object PropInfo(UAssetAPI.FieldTypes.FProperty p)
    {
        var info = new Dictionary<string, object?>
        {
            ["name"] = p.Name.ToString(),
            ["type"] = p.GetType().Name,
            ["flags"] = p.PropertyFlags.ToString(),
            ["flagValue"] = (uint)p.PropertyFlags,
            ["elementSize"] = p.ElementSize,
            ["arrayDim"] = p.ArrayDim.ToString(),
            ["objectFlags"] = p.Flags.ToString(),
        };
        if (p is UAssetAPI.FieldTypes.FObjectProperty op)
            info["class"] = op.PropertyClass.Index;
        if (p is UAssetAPI.FieldTypes.FBoolProperty bp)
        {
            info["nativeBool"] = bp.NativeBool;
            info["fieldSize"] = bp.FieldSize;
            info["byteOffset"] = bp.ByteOffset;
            info["byteMask"] = bp.ByteMask;
            info["fieldMask"] = bp.FieldMask;
        }
        if (p is UAssetAPI.FieldTypes.FArrayProperty ap && ap.Inner != null)
            info["inner"] = PropInfo(ap.Inner);
        return info;
    }
    var props = (fe.LoadedProperties ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>())
        .Select(PropInfo).ToArray();
    var refs = new List<object>();
    void WalkRefs(UAssetAPI.Kismet.Bytecode.KismetExpression? expr)
    {
        if (expr == null) return;
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalVariable lv)
            refs.Add(new { inst = "Local", name = lv.Variable.New?.Path?.LastOrDefault().ToString(),
                owner = lv.Variable.New?.ResolvedOwner.Index, names = lv.Variable.New?.Path?.Select(x => x.ToString()).ToArray() });
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable iv)
            refs.Add(new { inst = "Instance", name = iv.Variable.New?.Path?.LastOrDefault().ToString(),
                owner = iv.Variable.New?.ResolvedOwner.Index, names = iv.Variable.New?.Path?.Select(x => x.ToString()).ToArray() });
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_SetArray sa)
            refs.Add(new { inst = "SetArray", innerProp = sa.ArrayInnerProp?.Index,
                lhs = sa.AssigningProperty?.GetType().Name, count = sa.Elements?.Length ?? 0 });
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_LetObj lo)
            refs.Add(new { inst = "LetObj", var = lo.VariableExpression?.GetType().Name });
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool lb)
            refs.Add(new { inst = "LetBool", var = lb.VariableExpression?.GetType().Name });
        if (expr is UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalOutVariable lv2)
            refs.Add(new { inst = "LocalOut", name = lv2.Variable.New?.Path?.LastOrDefault().ToString(),
                owner = lv2.Variable.New?.ResolvedOwner.Index });
        var type = expr.GetType();
        foreach (var f in type.GetFields(System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance))
        {
            var v = f.GetValue(expr);
            if (v is UAssetAPI.Kismet.Bytecode.KismetExpression child)
                WalkRefs(child);
            else if (v is UAssetAPI.Kismet.Bytecode.KismetExpression[] arr)
                foreach (var c in arr) WalkRefs(c);
        }
    }
    foreach (var step in fe.ScriptBytecode ?? Array.Empty<UAssetAPI.Kismet.Bytecode.KismetExpression>())
        WalkRefs(step);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        name = fe.ObjectName.ToString(),
        flags = fe.FunctionFlags.ToString(),
        props,
        refs = refs.Take(24).ToArray(),
    }));
    return 0;
}

if (command == "class-info")
{
    var ce = asset.Exports.OfType<ClassExport>().FirstOrDefault();
    if (ce == null)
    {
        Console.Error.WriteLine("No class export.");
        return 4;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        name = ce.ObjectName.ToString(),
        super = ce.SuperStruct?.Index ?? 0,
        flags = ce.ClassFlags.ToString(),
        classWithin = ce.ClassWithin?.Index ?? 0,
        cdo = ce.ClassDefaultObject?.Index ?? 0,
        funcMap = ce.FuncMap?.Select(kv => new
        {
            name = kv.Key.ToString(), index = kv.Value.Index,
        }).ToArray(),
        children = ce.Children?.Select(x => x.Index).ToArray(),
        loadedProps = ce.LoadedProperties?.Length ?? 0,
        data = ce.Data?.Select(p => p.Name.ToString()).ToArray(),
    }));
    return 0;
}

// Dump the export table with preload dependency lists (diagnostics).
if (command == "export-table")
{
    var rows = asset.Exports.Select((e, i) => new
    {
        index = i + 1,
        name = e.ObjectName.ToString(),
        cls = e.ClassIndex?.ToString() ?? "",
        super = e.SuperIndex?.ToString() ?? "",
        outer = e.OuterIndex?.Index ?? 0,
        offset = e.SerialOffset,
        size = e.SerialSize,
        flags = e.ObjectFlags.ToString(),
        forced = e.bForcedExport,
        tpl = e.TemplateIndex?.ToString() ?? "",
        sbs = e.SerializationBeforeSerializationDependencies.Select(x => x.Index).ToArray(),
        cbs = e.CreateBeforeSerializationDependencies.Select(x => x.Index).ToArray(),
        sbc = e.SerializationBeforeCreateDependencies.Select(x => x.Index).ToArray(),
        cbc = e.CreateBeforeCreateDependencies.Select(x => x.Index).ToArray(),
    });
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, uasset_len = new FileInfo(path).Length, exports = rows,
    }));
    return 0;
}

if (command == "exports")
{
    var list = new List<object>();
    for (int i = 0; i < asset.Exports.Count; i++)
    {
        var exp = asset.Exports[i];
        var props = new List<string>();
        if (exp is NormalExport ne && ne.Data != null)
            props.AddRange(ne.Data.Select(p => p.Name.ToString()));
        list.Add(new
        {
            index = i + 1,
            type = exp.GetType().Name,
            name = exp.ObjectName.ToString(),
            class_ref = exp.ClassIndex?.ToString() ?? "",
            super_ref = exp.SuperIndex?.ToString() ?? "",
            super_struct = (exp as ClassExport)?.SuperStruct?.ToString() ?? "",
            outer = exp.OuterIndex?.Index ?? 0,
            serial_size = exp.SerialSize,
            flags = exp.ObjectFlags.ToString(),
            props,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        exports = list,
        imports = asset.Imports.Count,
    }));
    return 0;
}

// What the Atmospheric Condenser makes on places that aren't planets. The
// amounts are numbers on the condenser itself, so they can be read back.
if (command == "space-gas-get")
{
    var values = asset.Exports.OfType<NormalExport>()
        .First(e => e.ObjectName.ToString().StartsWith("Default__",
            StringComparison.Ordinal)).Data.OfType<FloatPropertyData>()
        .Where(p => p.Name.ToString().StartsWith("AOYGas_",
            StringComparison.Ordinal))
        .ToDictionary(p => p.Name.ToString(), p => p.Value);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, values,
    }));
    return 0;
}

// The condenser's own code asks which planet it is on every frame and drops
// its gas when there is none. Away from planets that code is put to sleep and
// this timer does the same work with AOY's gas list. On planets nothing
// changes.
if (command == "space-gas-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade space-gas-set <condenser.uasset> <spec.json>");
        return 2;
    }
    using var spaceSpec = System.Text.Json.JsonDocument.Parse(
        File.ReadAllText(args[2]));
    var gasRows = spaceSpec.RootElement.GetProperty("gases").EnumerateArray()
        .Select(g => (name: g.GetProperty("name").GetString()!,
                      path: g.GetProperty("path").GetString()!)).ToList();
    var placeRows = spaceSpec.RootElement.GetProperty("places").EnumerateArray()
        .Select(p => (key: p.GetProperty("key").GetString()!,
                      id: p.GetProperty("id").GetInt32())).ToList();
    var amountRows = spaceSpec.RootElement.GetProperty("amounts");
    const float StepSeconds = 0.1f;
    const int CanisterFill = 138600; // one gas, as the game adds it

    var condenser = asset.Exports.OfType<ClassExport>()
        .FirstOrDefault(e => e.ObjectName.ToString().EndsWith("_C"));
    var defaults = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
        e.ObjectName.ToString().StartsWith("Default__",
            StringComparison.Ordinal));
    if (condenser == null || defaults == null)
    {
        Console.Error.WriteLine("This isn't the Atmospheric Condenser.");
        return 4;
    }
    int condenserIndex = asset.Exports.IndexOf(condenser) + 1;
    foreach (var known in new[] { "FloatProperty", "None" })
        asset.AddNameReference(new FString(known));
    string AmountName(string key, string gas) => $"AOYGas_{key}_{gas}";

    void Number(string name, bool saved)
    {
        asset.AddNameReference(new FString(name));
        var have = condenser.LoadedProperties
            ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>();
        if (have.Any(p => p.Name.ToString() == name)) return;
        condenser.LoadedProperties = have.Append(
            new UAssetAPI.FieldTypes.FGenericProperty
            {
                SerializedType = new FName(asset, "FloatProperty"),
                Name = new FName(asset, name),
                Flags = EObjectFlags.RF_Public | EObjectFlags.RF_LoadCompleted,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 4,
                PropertyFlags = EPropertyFlags.CPF_Edit
                    | EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_DisableEditOnInstance
                    | (saved ? EPropertyFlags.CPF_SaveGame
                        : EPropertyFlags.CPF_None),
                RepNotifyFunc = new FName(asset, "None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
            }).ToArray();
    }

    foreach (var (key, _) in placeRows)
        foreach (var (gas, _) in gasRows)
        {
            string name = AmountName(key, gas);
            Number(name, false);
            float amount = amountRows.TryGetProperty(key, out var row)
                && row.TryGetProperty(gas, out var value)
                ? value.GetSingle() : 0f;
            defaults.Data.RemoveAll(p => p.Name.ToString() == name);
            defaults.Data.Add(new FloatPropertyData(new FName(asset, name))
                { Value = amount });
        }

    if (asset.Exports.OfType<FunctionExport>()
        .All(e => e.ObjectName.ToString() != "AOYSpaceGas"))
    {
        foreach (string name in new[] { "On", "Place", "Step", "Press", "First",
                     "Last", "Next", "Prev", "New", "Density", "Blocked",
                     "State", "Ratio", "Rate" })
            Number("AOYSpace" + name, false);
        Number("AOYSpacePick", true);
        Number("AOYSpaceRun", true);
        for (int k = 0; k < gasRows.Count; k++) Number("AOYSpaceGas" + k, false);

        // These assets store variables as a path only from this version on.
        var spaceRelease = CustomVersion.GetCustomVersionGuidFromFriendlyName(
            "FReleaseObjectVersion");
        int spaceNeeded = (int)UAssetAPI.CustomVersions
            .FReleaseObjectVersion.FFieldPathOwnerSerialization;
        var spaceEntry = asset.CustomVersionContainer
            .FirstOrDefault(v => v.Key == spaceRelease);
        if (spaceEntry == null || spaceEntry.Version < spaceNeeded)
        {
            Console.Error.WriteLine("This condenser file is too old to change.");
            return 4;
        }

        FPackageIndex Native(string module, string name, string kind = "Class")
            => EnsureAssetImport(asset, $"/Script/{module}/{name}", kind,
                "/Script/CoreUObject");
        FPackageIndex NativeFunction(string module, string owner, string name)
        {
            var ownerRef = Native(module, owner);
            for (int i = 0; i < asset.Imports.Count; i++)
                if (asset.Imports[i].ObjectName.ToString() == name
                    && asset.Imports[i].ClassName.ToString() == "Function"
                    && asset.Imports[i].OuterIndex.Index == ownerRef.Index)
                    return new FPackageIndex(-i - 1);
            return asset.AddImport(new Import("/Script/CoreUObject", "Function",
                ownerRef, name, false, asset));
        }
        KismetPropertyPointer Field(FPackageIndex owner, string name)
        {
            asset.AddNameReference(new FString(name));
            return new KismetPropertyPointer(new FFieldPath(
                new[] { new FName(asset, name) }, owner,
                asset.Exports.Count + 1));
        }
        int Size(Kx e)
        {
            using var ms = new MemoryStream();
            using var writer = new AssetBinaryWriter(ms, asset);
            return e.Write(writer) + 1;
        }
        var self = new FPackageIndex(condenserIndex);
        var baseClass = Native("Astro", "AtmosphericCondenserBase");
        var dataStruct = Native("Astro", "AtmosphericCondenserReplicationData",
            "ScriptStruct");
        var gasStruct = Native("Astro", "AtmosphericResource", "ScriptStruct");
        Kx F(float v) => new Kismet.EX_FloatConst { Value = v };
        Kx I(int v) => new Kismet.EX_IntConst { Value = v };
        Kx B(bool v) => v ? new Kismet.EX_True() : new Kismet.EX_False();
        Kx Me() => new Kismet.EX_Self();
        Kx Var(KismetPropertyPointer p)
            => new Kismet.EX_InstanceVariable { Variable = p };
        KismetPropertyPointer Mine(string name) => Field(self, "AOYSpace" + name);
        Kx N(string name) => Var(Mine(name));
        KismetPropertyPointer Own(string name) => Field(baseClass, name);
        Kx Call(string module, string owner, string name, params Kx[] p)
            => new Kismet.EX_CallMath
            {
                StackNode = NativeFunction(module, owner, name), Parameters = p,
            };
        Kx M(string name, params Kx[] p)
            => Call("Engine", "KismetMathLibrary", name, p);
        Kx Pick(Kx a, Kx b, Kx when) => M("SelectFloat", a, b, when);
        Kx Over(Kx a, float b) => M("Greater_FloatFloat", a, F(b));
        Kx Under(Kx a, float b) => M("LessEqual_FloatFloat", a, F(b));
        Kx And(Kx a, Kx b) => M("BooleanAND", a, b);
        Kx On(Kx target, KismetPropertyPointer result, Kx what)
            => new Kismet.EX_Context
            {
                ObjectExpression = target, Offset = (uint)Size(what),
                RValuePointer = result, ContextExpression = what,
            };
        Kx Method(string module, string owner, string name, params Kx[] p)
            => new Kismet.EX_FinalFunction
            {
                StackNode = NativeFunction(module, owner, name), Parameters = p,
            };
        Kx Ask(Kx target, string module, string owner, string name,
               params Kx[] p)
            => On(target, Field(NativeFunction(module, owner, name),
                "ReturnValue"), Method(module, owner, name, p));
        Kx Read(Kx target, string owner, string name)
        {
            var p = Field(Native("Astro", owner), name);
            return On(target, p, Var(p));
        }
        Kx Member(FPackageIndex of, string name, Kx from)
            => new Kismet.EX_StructMemberContext
            {
                StructMemberExpression = Field(of, name), StructExpression = from,
            };
        Kx Data() => Var(Own("ReplicationData"));
        Kx Gas(string name) => Member(gasStruct, name,
            Member(dataStruct, "CurrentAtmosphericResource", Data()));
        Kx Slot() => Var(Own("OutputSlotRef"));
        Kx Canister() => Call("Astro", "SlotsComponent", "GetSlotPrimaryItem",
            Slot());
        Kx Power() => Var(Own("PowerComponent"));
        Kx Harvest() => Var(Own("CurrentHarvestedAtmosphereAmount"));

        var code = new List<Kx>();
        var targets = new List<(Kx jump, string label)>();
        var labels = new Dictionary<string, int>();
        void Label(string name) => labels[name] = code.Count;
        void Let(KismetPropertyPointer p, Kx where, Kx value)
            => code.Add(new Kismet.EX_Let
                { Value = p, Variable = where, Expression = value });
        void Set(string name, Kx value) => Let(Mine(name), N(name), value);
        void SetData(string name, Kx value) => Let(Field(dataStruct, name),
            Member(dataStruct, name, Data()), value);
        void SetHarvest(Kx value)
            => Let(Own("CurrentHarvestedAtmosphereAmount"), Harvest(), value);
        void Unless(Kx condition, string label)
        {
            var jump = new Kismet.EX_JumpIfNot { BooleanExpression = condition };
            code.Add(jump);
            targets.Add((jump, label));
        }
        void Go(string label)
        {
            var jump = new Kismet.EX_Jump();
            code.Add(jump);
            targets.Add((jump, label));
        }
        void Finish()
        {
            code.Add(new Kismet.EX_Return
                { ReturnExpression = new Kismet.EX_Nothing() });
        }
        int Settle()
        {
            code.Add(new Kismet.EX_EndOfScript());
            var at = new List<int> { 0 };
            foreach (var step in code) at.Add(at[^1] + Size(step));
            foreach (var (jump, label) in targets)
                if (jump is Kismet.EX_JumpIfNot maybe)
                    maybe.CodeOffset = (uint)at[labels[label]];
                else ((Kismet.EX_Jump)jump).CodeOffset = (uint)at[labels[label]];
            return at[^1];
        }
        void Save(FunctionExport fn, int size)
        {
            fn.ScriptBytecode = code.ToArray();
            fn.ScriptBytecodeSize = size;
            var used = new SortedSet<int>();
            foreach (var step in code) CollectImports(step, used);
            foreach (int index in used.Reverse())
                AddPreloadDep(asset.Imports[-index - 1].ClassName.ToString()
                        == "ScriptStruct"
                    ? fn.SerializationBeforeSerializationDependencies
                    : fn.CreateBeforeSerializationDependencies,
                    new FPackageIndex(index));
            code = new List<Kx>();
            targets.Clear();
            labels.Clear();
        }
        void CheckCanister()
        {
            Set("Blocked", F(0));
            string open = "open" + code.Count;
            Unless(Call("Engine", "KismetSystemLibrary", "IsValid", Canister()),
                open);
            // Room for one more of this gas? False only asks.
            Set("Blocked", Pick(F(1), F(0), M("EqualEqual_IntInt",
                Ask(Read(Canister(), "PhysicalItem", "ItemComponent"), "Astro",
                    "ItemComponent", "AddItem", Gas("ResourceItemType"), I(1),
                    B(false)), I(0))));
            Label(open);
        }

        // Only the host runs condensers, like the game does.
        Unless(Method("Engine", "Actor", "HasAuthority"), "end");
        Unless(Call("Engine", "KismetSystemLibrary", "IsValid",
            Call("Astro", "PlanetStatics", "GetPlanet", Me(), B(true))),
            "space");
        Set("Run", F(0));
        Go("off");
        Label("space");
        Set("Place", M("Conv_IntToFloat", M("Conv_ByteToInt",
            Call("Astro", "PlanetStatics", "GetSolarBodyIdentifier",
                Call("Astro", "PlanetStatics", "GetSolarBody", Me(),
                    B(false))))));
        for (int k = 0; k < gasRows.Count; k++)
        {
            Kx amount = F(0);
            foreach (var (key, id) in placeRows)
                amount = Pick(Var(Field(self, AmountName(key, gasRows[k].name))),
                    amount, M("EqualEqual_FloatFloat", N("Place"), F(id)));
            Set("Gas" + k, amount);
        }
        foreach (string name in new[] { "First", "Last", "Next", "Prev" })
            Set(name, F(-1));
        for (int k = gasRows.Count - 1; k >= 0; k--)
        {
            Set("First", Pick(F(k), N("First"), Over(N("Gas" + k), 0)));
            Set("Next", Pick(F(k), N("Next"), And(Over(N("Gas" + k), 0),
                M("Less_FloatFloat", N("Pick"), F(k)))));
        }
        for (int k = 0; k < gasRows.Count; k++)
        {
            Set("Last", Pick(F(k), N("Last"), Over(N("Gas" + k), 0)));
            Set("Prev", Pick(F(k), N("Prev"), And(Over(N("Gas" + k), 0),
                Over(N("Pick"), k))));
        }
        Unless(M("GreaterEqual_FloatFloat", N("First"), F(0)), "off");
        Unless(Under(N("On"), 0), "awake");
        code.Add(Method("Engine", "Actor", "SetActorTickEnabled", B(false)));
        Set("On", F(1));
        Label("awake");

        // Which gas is chosen.
        Set("New", N("Pick"));
        Set("New", Pick(Pick(N("Next"), N("First"),
            M("GreaterEqual_FloatFloat", N("Next"), F(0))), N("New"),
            Over(N("Step"), 0)));
        Set("New", Pick(Pick(N("Prev"), N("Last"),
            M("GreaterEqual_FloatFloat", N("Prev"), F(0))), N("New"),
            M("Less_FloatFloat", N("Step"), F(0))));
        Set("Step", F(0));
        void FindDensity()
        {
            Set("Density", F(0));
            for (int k = 0; k < gasRows.Count; k++)
                Set("Density", Pick(N("Gas" + k), N("Density"),
                    M("EqualEqual_FloatFloat", N("New"), F(k))));
        }
        FindDensity();
        Set("New", Pick(N("First"), N("New"), Under(N("Density"), 0)));
        FindDensity();
        Unless(M("Not_PreBool", M("EqualEqual_FloatFloat", N("New"),
            N("Pick"))), "same");
        Set("Pick", N("New"));
        Set("Run", F(0));
        SetHarvest(F(0));
        Label("same");
        Kx type = new Kismet.EX_NoObject();
        for (int k = 0; k < gasRows.Count; k++)
            type = M("SelectClass", new Kismet.EX_ObjectConst
            {
                Value = EnsureBlueprintClassImport(asset, gasRows[k].path),
            }, type, M("EqualEqual_FloatFloat", N("Pick"), F(k)));
        code.Add(new Kismet.EX_LetObj
        {
            VariableExpression = Gas("ResourceItemType"),
            AssignmentExpression = type,
        });
        Let(Field(gasStruct, "Density"), Gas("Density"), N("Density"));
        CheckCanister();

        // The big button starts and stops it.
        Unless(Over(N("Press"), 0), "pressed");
        Set("Run", Pick(F(1), F(0), And(Under(N("Run"), 0),
            Under(N("Blocked"), 0))));
        SetHarvest(F(0));
        Set("Press", F(0));
        Label("pressed");

        // States: 1 can't start, 2 ready, 3 making gas, 4 waiting for power.
        Unless(Under(N("Run"), 0), "running");
        SetHarvest(F(0));
        Set("State", Pick(F(1), F(2), Over(N("Blocked"), 0)));
        Set("Ratio", Pick(F(0), F(1), Over(N("Blocked"), 0)));
        Set("Rate", F(0));
        Go("power");
        Label("running");
        Set("State", F(3));
        Unless(Over(N("Blocked"), 0), "filling");
        SetHarvest(F(0));
        Go("power");
        Label("filling");
        Unless(Under(Read(Power(), "PowerComponent", "CurrentAvailablePower"),
            0), "powered");
        Set("State", F(4));
        Go("power");
        Label("powered");
        Kx Needs() => Ask(Power(), "Astro", "PowerComponent",
            "GetNetPowerOutput");
        Unless(Over(M("Abs", Needs()), 0.0001f), "power");
        Set("Ratio", M("Abs", M("Divide_FloatFloat",
            Read(Power(), "PowerComponent", "NetActualLoad"), Needs())));
        Set("Rate", M("Multiply_FloatFloat", N("Ratio"), N("Density")));
        SetHarvest(M("Add_FloatFloat", Harvest(), M("Multiply_FloatFloat",
            M("Multiply_FloatFloat", N("Rate"), Var(Own("BaseProductionRate"))),
            F(StepSeconds))));
        Unless(M("GreaterEqual_FloatFloat", Harvest(), F(1)), "power");
        SetHarvest(M("Subtract_FloatFloat", Harvest(), F(1)));
        code.Add(Call("Astro", "SlotStatics", "AddItem", Slot(),
            Gas("ResourceItemType"), I(CanisterFill), F(0)));
        CheckCanister();
        Unless(And(Over(N("Blocked"), 0), M("Not_PreBool",
            Var(Own("bLoopProduction")))), "power");
        Set("Run", F(0));
        Set("State", F(1));
        SetHarvest(F(0));

        Label("power");
        var enable = Method("Astro", "PowerComponent", "SetEnabled",
            And(M("EqualEqual_FloatFloat", N("State"), F(3)),
                Under(N("Blocked"), 0)));
        code.Add(On(Power(), Field(NativeFunction("Astro", "PowerComponent",
            "SetEnabled"), "ReturnValue"), enable));

        // Tell the screen, the moving parts and the other players.
        Kx Whole(Kx v) => M("FFloor", v);
        SetData("CondenserState", M("Conv_IntToByte", Whole(N("State"))));
        Kx index = F(0), count = F(0);
        for (int k = 0; k < gasRows.Count; k++)
        {
            count = M("Add_FloatFloat", count,
                Pick(F(1), F(0), Over(N("Gas" + k), 0)));
            index = M("Add_FloatFloat", index, Pick(F(1), F(0),
                And(Over(N("Gas" + k), 0), Over(N("Pick"), k))));
        }
        SetData("SelectedOuputResourceIndex", Whole(index));
        SetData("NumPossibleProductionOutputs", Whole(count));
        SetData("ProductionEfficiency", N("Rate"));
        SetData("ProductionPowerRatio", N("Ratio"));
        SetData("CurrentHarvestedAtmosphereAmount", Harvest());
        code.Add(new Kismet.EX_LetObj
        {
            VariableExpression = Member(dataStruct, "CurrentPlanet", Data()),
            AssignmentExpression = new Kismet.EX_NoObject(),
        });
        asset.AddNameReference(new FString("HandleReplicatedData"));
        code.Add(new Kismet.EX_LocalVirtualFunction
        {
            VirtualFunctionName = new FName(asset, "HandleReplicatedData"),
            Parameters = new[] { B(false) },
        });
        Let(Own("PrevReplicationData"), Var(Own("PrevReplicationData")), Data());
        Go("end");

        Label("off");
        Unless(Over(N("On"), 0), "end");
        Set("On", F(0));
        code.Add(Method("Engine", "Actor", "SetActorTickEnabled", B(true)));
        Label("end");
        Finish();
        int mainSize = Settle();

        var gasFunction = new FunctionExport(condenser)
        {
            ObjectName = new FName(asset, "AOYSpaceGas"),
            OuterIndex = self,
            ClassIndex = Native("CoreUObject", "Function"),
            TemplateIndex = EnsureDefaultObjectImport(asset,
                "Default__Function", "Function", "/Script/CoreUObject",
                "/Script/CoreUObject"),
            SuperStruct = new FPackageIndex(0),
            SuperIndex = new FPackageIndex(0),
            FunctionFlags = EFunctionFlags.FUNC_Public
                | EFunctionFlags.FUNC_BlueprintCallable,
            Data = new List<PropertyData>(),
            Field = new UAssetAPI.FieldTypes.UField
                { Next = new FPackageIndex(0) },
            Children = Array.Empty<FPackageIndex>(),
            LoadedProperties = Array.Empty<UAssetAPI.FieldTypes.FProperty>(),
            ObjectFlags = EObjectFlags.RF_Public,
            Extras = new byte[FunctionTailSize],
        };
        gasFunction.CreateBeforeSerializationDependencies.Clear();
        gasFunction.SerializationBeforeSerializationDependencies.Clear();
        gasFunction.SerializationBeforeCreateDependencies.Clear();
        gasFunction.CreateBeforeCreateDependencies.Clear();
        AddPreloadDep(gasFunction.CreateBeforeCreateDependencies, self);
        Save(gasFunction, mainSize);
        asset.Exports.Add(gasFunction);
        var gasFunctionRef = new FPackageIndex(asset.Exports.Count);
        condenser.FuncMap[new FName(asset, "AOYSpaceGas")] = gasFunctionRef;
        condenser.Children = condenser.Children.Append(gasFunctionRef).ToArray();
        AddPreloadDep(condenser.CreateBeforeSerializationDependencies,
            gasFunctionRef);

        FunctionExport Existing(string name)
            => asset.Exports.OfType<FunctionExport>()
                .First(e => e.ObjectName.ToString() == name);
        var begin = Existing("ReceiveBeginPlay");
        code.Add(Call("Engine", "KismetSystemLibrary", "K2_SetTimer", Me(),
            new Kismet.EX_StringConst { Value = "AOYSpaceGas" }, F(StepSeconds),
            B(true), F(0), F(0)));
        code.AddRange(begin.ScriptBytecode.SkipLast(1));
        int beginSize = Settle();
        Save(begin, beginSize);
        foreach (var (name, number, value) in new[] {
            ("OnCycleLeft", "Step", -1f), ("OnCycleRight", "Step", 1f),
            ("OnActivatedThroughControlPanel", "Press", 1f) })
        {
            var button = Existing(name);
            Unless(Over(N("On"), 0), "original");
            Set(number, F(value));
            Finish();
            Label("original");
            code.AddRange(button.ScriptBytecode.SkipLast(1));
            int buttonSize = Settle();
            Save(button, buttonSize);
        }
    }
    try { SaveAsset(asset, path); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, places = placeRows.Count, gases = gasRows.Count,
    }));
    return 0;
}

// The condenser's screen says "no gas" whenever there is no planet. This makes
// it look at the gas first.
if (command == "space-gas-screen")
{
    var update = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == "UpdateInfo");
    var steps = update?.ScriptBytecode?.ToList();
    int planetCheck = steps?.FindIndex(s => s is Kismet.EX_JumpIfNot) ?? -1;
    int gasCheck = steps?.FindIndex(s => s is Kismet.EX_LetBool let
        && let.AssignmentExpression is Kismet.EX_CallMath call
        && call.StackNode.Index < 0
        && asset.Imports[-call.StackNode.Index - 1].ObjectName.ToString()
            == "IsValidClass") ?? -1;
    if (update == null || steps == null || planetCheck < 0 || gasCheck < 0)
    {
        Console.Error.WriteLine("This isn't the condenser's screen.");
        return 4;
    }
    int StepSize(Kx e)
    {
        using var ms = new MemoryStream();
        using var writer = new AssetBinaryWriter(ms, asset);
        return e.Write(writer) + 1;
    }
    var starts = new List<int> { 0 };
    foreach (var step in steps) starts.Add(starts[^1] + StepSize(step));
    var noPlanet = (Kismet.EX_JumpIfNot)steps[planetCheck];
    int noGas = starts.IndexOf((int)noPlanet.CodeOffset);
    int end = steps.Count - 1;
    bool unexpected = noGas < gasCheck + 1 || noGas >= end;
    bool already = noGas > 0 && steps[noGas] is Kismet.EX_JumpIfNot;
    if (!already)
    {
        if (unexpected)
        {
            Console.Error.WriteLine("The condenser's screen isn't as expected.");
            return 4;
        }
        var gasKnown = ((Kismet.EX_LetBool)steps[gasCheck]).AssignmentExpression;
        var added = new Kx[]
        {
            new Kismet.EX_JumpIfNot
            {
                BooleanExpression = gasKnown,
                CodeOffset = noPlanet.CodeOffset,
            },
            steps[noGas], steps[noGas + 1], // the place's name and picture
            new Kismet.EX_Jump { CodeOffset = (uint)starts[gasCheck] },
        };
        noPlanet.CodeOffset = (uint)starts[end];
        steps.InsertRange(end, added);
        update.ScriptBytecode = steps.ToArray();
        update.ScriptBytecodeSize = starts[^1] + added.Sum(StepSize);
        try { SaveAsset(asset, path); }
        catch (Exception ex)
        {
            Console.Error.WriteLine(
                $"Save failed: {ex.GetType().Name}: {ex.Message}");
            return 1;
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, changed = !already,
    }));
    return 0;
}

if (command == "bytecode")
{
    string? filter = args.Length >= 3 ? args[2] : null;
    typeof(KismetSerializer)
        .GetField("asset", System.Reflection.BindingFlags.Public
                          | System.Reflection.BindingFlags.NonPublic
                          | System.Reflection.BindingFlags.Static)
        ?.SetValue(null, asset);
    var funcs = new List<object>();
    foreach (var exp in asset.Exports)
    {
        if (exp is not FunctionExport fe)
            continue;
        string name = fe.ObjectName.ToString();
        if (filter != null && name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0)
            continue;
        object? script;
        try
        {
            var jarray = KismetSerializer.SerializeScript(fe.ScriptBytecode);
            using var doc = System.Text.Json.JsonDocument.Parse(jarray.ToString());
            script = doc.RootElement.Clone();
        }
        catch (Exception ex)
        {
            script = new { error = $"{ex.GetType().Name}: {ex.Message}" };
        }
        funcs.Add(new { name, size = fe.ScriptBytecodeSize, script });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, functions = funcs }));
    return 0;
}

if (command == "tex-extras")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade tex-extras <file.uasset> <out.bin>");
        return 2;
    }
    var exports = asset.Exports;
    var target = exports.OfType<NormalExport>()
        .OrderByDescending(e => e.Extras?.Length ?? 0).FirstOrDefault();
    if (target == null)
    {
        Console.Error.WriteLine("No normal export found.");
        return 4;
    }
    var extras = target.Extras ?? Array.Empty<byte>();
    File.WriteAllBytes(args[2], extras);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, export = target.ObjectName.ToString(),
        extras = extras.Length,
        head = BitConverter.ToString(extras.Take(32).ToArray()),
    }));
    return 0;
}

if (command == "verify")
{
    bool ok;
    try
    {
        ok = asset.VerifyBinaryEquality();
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Verify failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var exports = asset.Exports.Select((e, i) => new
    {
        index = i + 1,
        name = e.ObjectName.ToString(),
        kind = e.GetType().Name,
    }).ToList();
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        binary_equal = ok,
        export_count = exports.Count,
        exports,
    }));
    return ok ? 0 : 3;
}

if (command == "dump")
{
    var rows = new List<object>();
    foreach (var exp in asset.Exports)
    {
        if (exp is DataTableExport dt && dt.Table?.Data != null)
        {
            int ri = 0;
            foreach (var row in dt.Table.Data)
            {
                var fields = new Dictionary<string, string>();
                foreach (var prop in row.Value)
                    fields[prop.Name.ToString()] = FlatProp(prop);
                rows.Add(new { table = exp.ObjectName.ToString(), row = row.Name.ToString(), index = ri++, fields });
            }
        }
        if (exp is StringTableExport ste && ste.Table != null)
        {
            try
            {
                foreach (var kv in ste.Table)
                {
                    if (kv.Key is null) continue;
                    rows.Add(new
                    {
                        table = exp.ObjectName.ToString(),
                        key = kv.Key.ToString(),
                        value = kv.Value?.ToString() ?? "",
                    });
                }
            }
            catch
            {
                // Some expansion string tables use data UAssetAPI cannot
                // enumerate safely; skip them instead of failing the dump.
            }
        }
        if (exp is NormalExport ne && ne.Data != null)
        {
            foreach (var prop in ne.Data)
                rows.Add(new { table = exp.ObjectName.ToString(), prop = DumpProp(prop, 0) });
        }
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, rows }));
    return 0;
}

if (command == "sections")
{
    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    var sections = new List<object>();
    foreach (var kv in tradeMap.Value)
    {
        if (kv.Key is not ObjectPropertyData skey)
            continue;
        var rows = new List<object>();
        var inner = InnerRows(kv.Value);
        if (inner != null)
        {
            foreach (var row in inner.Value)
            {
                if (row.Key is ObjectPropertyData rok && row.Value is FloatPropertyData f)
                {
                    rows.Add(new
                    {
                        item_ref = rok.Value.Index,
                        item_name = ImportName(asset, rok.Value.Index),
                        item_path = ImportPackagePath(asset, rok.Value.Index),
                        value = f.Value,
                    });
                }
            }
        }
        sections.Add(new
        {
            key_ref = skey.Value.Index,
            key_name = ImportName(asset, skey.Value.Index),
            key_path = ImportPackagePath(asset, skey.Value.Index),
            rows,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, sections }));
    return 0;
}

if (command == "trade-set-order")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade trade-set-order <file.uasset> <order.json>");
        return 2;
    }
    string orderFile = args[2];
    if (!File.Exists(orderFile))
    {
        Console.Error.WriteLine($"Order file not found: {orderFile}");
        return 2;
    }
    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    var sectionOrder = new List<int>();
    var itemOrder = new Dictionary<int, List<int>>();
    try
    {
        using var odoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(orderFile));
        if (odoc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
        {
            Console.Error.WriteLine("Order JSON must be an array of { key_ref, items }.");
            return 2;
        }
        foreach (var sec in odoc.RootElement.EnumerateArray())
        {
            if (!sec.TryGetProperty("key_ref", out var kr) || !kr.TryGetInt32(out int keyRef))
                continue;
            sectionOrder.Add(keyRef);
            var items = new List<int>();
            if (sec.TryGetProperty("items", out var arr)
                && arr.ValueKind == System.Text.Json.JsonValueKind.Array)
            {
                foreach (var it in arr.EnumerateArray())
                    if (it.TryGetInt32(out int iv))
                        items.Add(iv);
            }
            itemOrder[keyRef] = items;
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad order JSON: {ex.Message}");
        return 2;
    }

    void ApplyOrder(TMap<PropertyData, PropertyData> map, List<int> wanted,
                    Func<PropertyData, int> keyOf)
    {
        var remaining = new List<KeyValuePair<PropertyData, PropertyData>>(map);
        var ordered = new List<KeyValuePair<PropertyData, PropertyData>>();
        foreach (var want in wanted)
        {
            for (int i = 0; i < remaining.Count; i++)
            {
                if (keyOf(remaining[i].Key) == want)
                {
                    ordered.Add(remaining[i]);
                    remaining.RemoveAt(i);
                    break;
                }
            }
        }
        ordered.AddRange(remaining);
        map.Clear();
        foreach (var kv in ordered)
            map.Add(kv.Key, kv.Value);
    }
    int KeyRef(PropertyData p) =>
        p is ObjectPropertyData ok ? ok.Value.Index : int.MinValue;

    foreach (var kv in tradeMap.Value.ToList())
    {
        if (kv.Key is not ObjectPropertyData skey)
            continue;
        var inner = InnerRows(kv.Value);
        if (inner == null)
            continue;
        if (itemOrder.TryGetValue(skey.Value.Index, out var wanted))
            ApplyOrder(inner.Value, wanted, KeyRef);
    }
    ApplyOrder(tradeMap.Value, sectionOrder, KeyRef);

    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        command,
        sections = sectionOrder.Count,
    }));
    return 0;
}

if (command == "resolve")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine($"Usage: AOYTrade resolve <file.uasset> <name>");
        return 2;
    }
    string want = args[2];
    for (int pass = 0; pass < 3; pass++)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            string have = asset.Imports[i].ObjectName.ToString();
            bool match = pass switch
            {
                0 => have == want,
                1 => have.EndsWith("_C") && have[..^2] == want,
                _ => string.Equals(have.EndsWith("_C") ? have[..^2] : have, want, StringComparison.OrdinalIgnoreCase),
            };
            if (match)
            {
                Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
                {
                    file = path,
                    name = want,
                    item_ref = -i - 1,
                }));
                return 0;
            }
        }
    }
    Console.Error.WriteLine($"Item is not referenced by this file: {want}");
    return 4;
}

if (command == "add-section")
{
    if (args.Length < 3 || !int.TryParse(args[2], out int keyRef))
    {
        Console.Error.WriteLine($"Usage: AOYTrade add-section <file.uasset> <key_ref>");
        return 2;
    }
    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    foreach (var kv in tradeMap.Value)
    {
        if (kv.Key is ObjectPropertyData ok && ok.Value.Index == keyRef)
        {
            Console.Error.WriteLine("That section already exists.");
            return 4;
        }
    }
    var last = tradeMap.Value.Last();
    var newKey = (ObjectPropertyData)last.Key.Clone();
    newKey.Value = new FPackageIndex(keyRef);
    if (last.Value is not StructPropertyData template)
    {
        Console.Error.WriteLine("Unexpected section layout, refusing to modify.");
        return 4;
    }
    var newStruct = (StructPropertyData)template.Clone();
    bool cleared = false;
    foreach (var prop in newStruct.Value)
    {
        if (prop is MapPropertyData m)
        {
            m.Value.Clear();
            cleared = true;
        }
    }
    if (!cleared)
    {
        Console.Error.WriteLine("Unexpected section layout, refusing to modify.");
        return 4;
    }
    tradeMap.Value.Add(newKey, newStruct);
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, command, key_ref = keyRef }));
    return 0;
}

if (command == "remove-section")
{
    if (args.Length < 3 || !int.TryParse(args[2], out int keyRef))
    {
        Console.Error.WriteLine($"Usage: AOYTrade remove-section <file.uasset> <key_ref>");
        return 2;
    }
    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    if (tradeMap.Value.Count <= 1)
    {
        Console.Error.WriteLine("Cannot remove the last remaining section.");
        return 4;
    }
    PropertyData? victim = null;
    foreach (var kv in tradeMap.Value)
    {
        if (kv.Key is ObjectPropertyData ok && ok.Value.Index == keyRef)
        {
            victim = kv.Key;
            break;
        }
    }
    if (victim == null)
    {
        Console.Error.WriteLine($"No such trade section: {keyRef}");
        return 4;
    }
    tradeMap.Value.Remove(victim);
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, command, key_ref = keyRef }));
    return 0;
}

if (command is "add-row" or "remove-row")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine($"Usage: AOYTrade {command} <file.uasset> <section_ref> <item_ref> [value]");
        return 2;
    }
    if (!int.TryParse(args[2], out int sectionRef) || !int.TryParse(args[3], out int itemRef))
    {
        Console.Error.WriteLine("section_ref and item_ref must be integers (e.g. -43, -34).");
        return 2;
    }
    float value = 0;
    if (command == "add-row")
    {
        if (args.Length < 5 || !float.TryParse(args[4], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out value))
        {
            Console.Error.WriteLine($"Usage: AOYTrade add-row <file.uasset> <section_ref> <item_ref> <value>");
            return 2;
        }
        if (value is < 0 or > 1000000)
        {
            Console.Error.WriteLine($"Bad trade value: {args[4]}");
            return 4;
        }
    }

    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    PropertyData? sectionKey = null;
    MapPropertyData? inner = null;
    foreach (var kv in tradeMap.Value)
    {
        if (kv.Key is ObjectPropertyData ok && ok.Value.Index == sectionRef)
        {
            sectionKey = kv.Key;
            inner = InnerRows(kv.Value);
            break;
        }
    }
    if (sectionKey == null || inner == null)
    {
        Console.Error.WriteLine($"No such trade section: {sectionRef}");
        return 4;
    }

    if (command == "add-row")
    {
        foreach (var kv in inner.Value)
        {
            if (kv.Key is ObjectPropertyData ok && ok.Value.Index == itemRef)
            {
                Console.Error.WriteLine($"Item {itemRef} is already in section {sectionRef}.");
                return 4;
            }
        }
        var template = FirstRowTemplate(tradeMap);
        if (template.row == null)
        {
            Console.Error.WriteLine(template.error ?? "No existing trade row to use as a template.");
            return 4;
        }
        var templateKey = (ObjectPropertyData)template.row.Value.Key.Clone();
        templateKey.Value = new FPackageIndex(itemRef);
        var templateVal = (FloatPropertyData)template.row.Value.Value.Clone();
        templateVal.Value = value;
        inner.Value.Add(templateKey, templateVal);
    }
    else // remove-row
    {
        PropertyData? victim = null;
        foreach (var kv in inner.Value)
        {
            if (kv.Key is ObjectPropertyData ok && ok.Value.Index == itemRef)
            {
                victim = kv.Key;
                break;
            }
        }
        if (victim == null)
        {
            Console.Error.WriteLine($"Item {itemRef} is not in section {sectionRef}.");
            return 4;
        }
        inner.Value.Remove(victim);
    }

    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        command,
        section_ref = sectionRef,
        item_ref = itemRef,
        value,
    }));
    return 0;
}

if (command == "add-rows")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade add-rows <file.uasset> <section_ref> <rows.json>");
        return 2;
    }
    if (!int.TryParse(args[2], out int bulkSectionRef))
    {
        Console.Error.WriteLine("section_ref must be an integer (e.g. -43).");
        return 2;
    }
    string rowsFile = args[3];
    if (!File.Exists(rowsFile))
    {
        Console.Error.WriteLine($"Rows file not found: {rowsFile}");
        return 2;
    }
    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    MapPropertyData? bulkInner = null;
    foreach (var kv in tradeMap.Value)
    {
        if (kv.Key is ObjectPropertyData ok && ok.Value.Index == bulkSectionRef)
        {
            bulkInner = InnerRows(kv.Value);
            break;
        }
    }
    if (bulkInner == null)
    {
        Console.Error.WriteLine($"No such trade section: {bulkSectionRef}");
        return 4;
    }
    var bulkTemplate = FirstRowTemplate(tradeMap);
    if (bulkTemplate.row == null)
    {
        Console.Error.WriteLine(bulkTemplate.error ?? "No existing trade row to use as a template.");
        return 4;
    }

    var already = new HashSet<string>(StringComparer.Ordinal);
    foreach (var kv in bulkInner.Value)
        if (kv.Key is ObjectPropertyData ok)
            already.Add(ImportName(asset, ok.Value.Index));

    var added = new List<object>();
    var skipped = new List<string>();
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(rowsFile));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad rows JSON: {ex.Message}");
        return 2;
    }
    using (doc)
    {
        if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
        {
            Console.Error.WriteLine("Rows JSON must be an array of { path, value } objects.");
            return 2;
        }
        foreach (var spec in doc.RootElement.EnumerateArray())
        {
            string objectPath = spec.TryGetProperty("path", out var pv) ? (pv.GetString() ?? "") : "";
            float value = spec.TryGetProperty("value", out var vv) ? (float)vv.GetDouble() : 0.5f;
            value = Math.Clamp(value, 0f, 1000000f);
            var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
            if (bits.Length < 3 || !objectPath.StartsWith("/"))
            {
                skipped.Add(objectPath + " (bad object path)");
                continue;
            }
            string objName = bits[^1];
            string pkgPath = bits.Length >= 2 && bits[^2] == objName
                ? "/" + string.Join("/", bits[..^1])
                : objectPath;

            FPackageIndex packageRef = new FPackageIndex(0);
            bool havePackage = false;
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkgPath)
                {
                    packageRef = new FPackageIndex(-i - 1);
                    havePackage = true;
                    break;
                }
            }
            if (!havePackage)
                packageRef = asset.AddImport(new Import("/Script/CoreUObject", "Package", new FPackageIndex(0), pkgPath, false, asset));

            string className = objName.EndsWith("_C", StringComparison.Ordinal)
                ? objName : objName + "_C";
            FPackageIndex objectRef = new FPackageIndex(0);
            bool haveObject = false;
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ObjectName.ToString() == className
                    && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                    && imp.OuterIndex.Index == packageRef.Index)
                {
                    objectRef = new FPackageIndex(-i - 1);
                    haveObject = true;
                    break;
                }
            }
            if (!haveObject)
                objectRef = asset.AddImport(new Import("/Script/Engine", "BlueprintGeneratedClass", packageRef, className, false, asset));

            if (already.Contains(objName))
            {
                skipped.Add(objName + " (already in section)");
                continue;
            }
            var key = (ObjectPropertyData)bulkTemplate.row.Value.Key.Clone();
            key.Value = new FPackageIndex(objectRef.Index);
            var val = (FloatPropertyData)bulkTemplate.row.Value.Value.Clone();
            val.Value = value;
            bulkInner.Value.Add(key, val);
            already.Add(objName);
            added.Add(new { name = objName, path = objectPath, item_ref = objectRef.Index, value });
        }
    }

    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        command,
        section_ref = bulkSectionRef,
        added_count = added.Count,
        skipped_count = skipped.Count,
        added,
        skipped,
    }));
    return 0;
}

if (command == "refpaths")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade refpaths <file.uasset> <ExportName> <PropPath>");
        return 2;
    }
    var steps = ParsePath($"{args[2]}.{args[3]}");
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[3]}");
        return 2;
    }
    var arr = Navigate(asset, steps, out string? refErr) as ArrayPropertyData;
    if (arr == null)
    {
        Console.Error.WriteLine(refErr ?? $"No array property: {args[3]}");
        return 4;
    }
    var resolved = new List<object>();
    for (int i = 0; i < arr.Value.Length; i++)
    {
        if (arr.Value[i] is not ObjectPropertyData op)
            continue;
        int refv = op.Value.Index;
        resolved.Add(new
        {
            index = i,
            item_ref = refv,
            item_name = ImportName(asset, refv),
            object_path = ImportObjectPath(asset, refv),
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, export = args[2], prop = args[3], items = resolved }));
    return 0;
}

if (command == "printer")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade printer <file.uasset> <ExportName.PropPath>");
        return 2;
    }
    var steps = ParsePath(args[2]);
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    var bpArr = Navigate(asset, steps, out string? bpErr) as ArrayPropertyData;
    if (bpArr == null)
    {
        Console.Error.WriteLine(bpErr ?? $"No array property: {args[2]}");
        return 4;
    }
    string? contentRoot = args.Length >= 4 ? Path.GetFullPath(args[3]) : FindContentRoot(path);
    if (contentRoot == null)
    {
        Console.Error.WriteLine("Could not locate the Astro/Content root for this asset.");
        return 1;
    }
    var cache = new Dictionary<string, UAsset?>(StringComparer.OrdinalIgnoreCase);
    UAsset? LoadCached(string file)
    {
        if (cache.TryGetValue(file, out var hit))
            return hit;
        UAsset? loaded = null;
        if (File.Exists(file))
        {
            try { loaded = new UAsset(file, EngineVersion.VER_UE4_27); } catch { loaded = null; }
        }
        cache[file] = loaded;
        return loaded;
    }
    string MapObjectPath(string objPath)
    {
        string rel = objPath.StartsWith("/Game/") ? objPath.Substring(6) : objPath.TrimStart('/');
        var parts = rel.Split('/', StringSplitOptions.RemoveEmptyEntries).ToList();
        if (parts.Count == 0) return "";
        string leaf = parts[^1];
        string baseName = leaf.StartsWith("Default__") ? leaf.Substring(9) : leaf;
        List<string> dir;
        if (parts.Count >= 2 && (parts[^2] == leaf || parts[^2] == baseName))
            dir = parts.Take(parts.Count - 2).ToList();
        else
            dir = parts.Take(parts.Count - 1).ToList();
        return Path.Combine([contentRoot, .. dir, baseName + ".uasset"]);
    }
    List<object> ReadRecipe(UAsset itemAsset, out string exportName)
    {
        exportName = "";
        var list = new List<object>();
        foreach (var exp in itemAsset.Exports)
        {
            if (exp is not NormalExport ne || ne.Data == null) continue;
            string recipeProp = ne.Data.Any(p => p is BoolPropertyData b
                    && p.Name.ToString() == "bHasAltConstructionRecipe" && b.Value)
                ? "AltConstructionRecipe" : "ConstructionRecipe";
            foreach (var prop in ne.Data)
            {
                if (prop is not StructPropertyData recipe || prop.Name.ToString() != recipeProp) continue;
                if (exportName.Length == 0)
                    exportName = exp.ObjectName.ToString();
                foreach (var inner in recipe.Value)
                {
                    if (inner is not ArrayPropertyData ingArray || inner.Name.ToString() != "Ingredients") continue;
                    for (int i = 0; i < ingArray.Value.Length; i++)
                    {
                        if (ingArray.Value[i] is not StructPropertyData ing) continue;
                        int refv = 0; float cnt = 0;
                        foreach (var p in ing.Value)
                        {
                            if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData io) refv = io.Value.Index;
                            else if (p.Name.ToString() == "Count" && p is FloatPropertyData fc) cnt = fc.Value;
                        }
                        list.Add(new { index = i, item_ref = refv, item_name = ImportName(itemAsset, refv), count = cnt });
                    }
                }
            }
        }
        return list;
    }
    var results = new List<object>();
    for (int i = 0; i < bpArr.Value.Length; i++)
    {
        if (bpArr.Value[i] is not ObjectPropertyData op)
            continue;
        int bpRef = op.Value.Index;
        string bpName = ImportName(asset, bpRef);
        string bpPath = ImportObjectPath(asset, bpRef);
        string bpPackagePath = ImportPackagePath(asset, bpRef);
        string bpFile = MapObjectPath(bpPath);
        UAsset? bpAsset = LoadCached(bpFile);
        string itemName = bpName;
        string itemPath = bpPath;
        int itemRef = bpRef;
        UAsset? recipeAsset = null;
        string recipeFile = "";
        if (bpAsset != null)
        {
            // Prefer the blueprint's Item.ItemType; fall back to a recipe on the blueprint itself.
            bool foundItemType = false;
            foreach (var exp in bpAsset.Exports)
            {
                if (exp is not NormalExport ne || ne.Data == null) continue;
                foreach (var p in ne.Data)
                {
                    if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData io)
                    {
                        itemRef = io.Value.Index;
                        itemName = ImportName(bpAsset, itemRef);
                        itemPath = ImportObjectPath(bpAsset, itemRef);
                        foundItemType = true;
                        break;
                    }
                }
                if (foundItemType) break;
            }
            bool hasRecipe = bpAsset.Exports.OfType<NormalExport>()
                .Any(ne => ne.Data != null && ne.Data.Any(p =>
                    p.Name.ToString() is "ConstructionRecipe" or "AltConstructionRecipe"));
            if (hasRecipe)
            {
                recipeAsset = bpAsset;
                recipeFile = bpFile;
            }
        }
        if (recipeAsset == null && itemPath.Length > 0)
        {
            string f = MapObjectPath(itemPath);
            recipeAsset = LoadCached(f);
            recipeFile = f;
        }
        string recipeExport = "";
        var ingredients = recipeAsset != null ? ReadRecipe(recipeAsset, out recipeExport) : new List<object>();
        string gameRoot = Path.GetFullPath(Path.Combine(contentRoot, "..", ".."));
        string recipeRel = recipeFile.Length > 0 ? Path.GetRelativePath(gameRoot, recipeFile).Replace('\\', '/') : "";
        results.Add(new
        {
            index = i,
            blueprint_ref = bpRef,
            blueprint_name = bpName,
            blueprint_path = bpPackagePath,
            item_ref = itemRef,
            item_name = itemName,
            item_path = itemPath,
            recipe_file = recipeRel,
            recipe_export = recipeExport,
            ingredients,
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, export = steps[0].name, prop = args[2], items = results }));
    return 0;
}

if (command == "printer-set")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade printer-set <file.uasset> <ExportName.PropPath> <refs.json> [exact]");
        return 2;
    }
    bool exact = args.Length >= 5
                 && args[4].Equals("exact", StringComparison.OrdinalIgnoreCase);
    var setSteps = ParsePath(args[2]);
    if (setSteps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    var refArr = Navigate(asset, setSteps, out string? setErr) as ArrayPropertyData;
    if (refArr == null)
    {
        Console.Error.WriteLine(setErr ?? $"No array property: {args[2]}");
        return 4;
    }
    string refsFile = args[3];
    if (!File.Exists(refsFile))
    {
        Console.Error.WriteLine($"Refs file not found: {refsFile}");
        return 2;
    }
    var desired = new List<string>();
    try
    {
        using var rdoc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(refsFile));
        if (rdoc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
        {
            Console.Error.WriteLine("Refs JSON must be an array of object paths.");
            return 2;
        }
        foreach (var el in rdoc.RootElement.EnumerateArray())
        {
            string s = el.GetString() ?? "";
            if (s.Length > 0)
                desired.Add(s);
        }
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Bad refs JSON: {ex.Message}");
        return 2;
    }

    var existing = new List<(string Path, ObjectPropertyData Element)>();
    var lookup = new Dictionary<string, ObjectPropertyData>(StringComparer.OrdinalIgnoreCase);
    foreach (var el in refArr.Value)
    {
        if (el is not ObjectPropertyData op)
            continue;
        string raw = ImportObjectPath(asset, op.Value.Index);
        string canon = ImportPackagePath(asset, op.Value.Index);
        existing.Add((canon, op));
        foreach (var key in new[] { canon, raw, PackagePath(raw) })
        {
            if (!string.IsNullOrEmpty(key))
                lookup.TryAdd(key, op);
        }
    }
    ObjectPropertyData? elementTemplate = existing.Count > 0 ? existing[0].Element : null;

    FPackageIndex EnsurePackage(string pkgPath)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkgPath)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/CoreUObject", "Package", new FPackageIndex(0), pkgPath, false, asset));
    }
    FPackageIndex EnsureClass(FPackageIndex packageRef, string objName)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ObjectName.ToString() == objName
                && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                && imp.OuterIndex.Index == packageRef.Index)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/Engine", "BlueprintGeneratedClass", packageRef, objName, false, asset));
    }

    var newValue = new List<PropertyData>();
    var used = new HashSet<ObjectPropertyData>();
    int addedCount = 0;
    foreach (var p in desired)
    {
        if (lookup.TryGetValue(p, out var found))
        {
            if (used.Add(found))
                newValue.Add(found);
            continue;
        }
        if (elementTemplate == null)
        {
            Console.Error.WriteLine("Array has no elements to use as a template; cannot add refs.");
            return 4;
        }
        var bits = p.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            continue;
        string objName = bits[^1];
        string className = objName.EndsWith("_C", StringComparison.Ordinal)
            ? objName : objName + "_C";
        string pkgPath = bits[^2] == objName ? "/" + string.Join('/', bits[..^1]) : p;
        var pkgRef = EnsurePackage(pkgPath);
        var clsRef = EnsureClass(pkgRef, className);
        var clone = (ObjectPropertyData)elementTemplate.Clone();
        clone.Value = new FPackageIndex(clsRef.Index);
        newValue.Add(clone);
        addedCount++;
    }
    int keptCount = 0;
    if (!exact)
    {
        foreach (var (p, el) in existing)
        {
            if (used.Add(el))
            {
                newValue.Add(el);
                keptCount++;
            }
        }
    }
    refArr.Value = newValue.ToArray();
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        export = setSteps[0].name,
        prop = args[2],
        count = newValue.Count,
        added = addedCount,
        kept = keptCount,
    }));
    return 0;
}

if (command == "imports")
{
    var list = new List<object>();
    for (int i = 0; i < asset.Imports.Count; i++)
    {
        int refv = -i - 1;
        var imp = asset.Imports[i];
        list.Add(new
        {
            item_ref = refv,
            item_name = ImportName(asset, refv),
            object_path = ImportObjectPath(asset, refv),
            class_package = imp.ClassPackage?.ToString() ?? "",
            class_name = imp.ClassName?.ToString() ?? "",
            outer_index = imp.OuterIndex.Index,
            package_name = imp.PackageName?.ToString() ?? "",
        });
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, imports = list }));
    return 0;
}

if (command == "recipe")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade recipe <file.uasset> <ExportName> <get|set-count|add|remove> [...]");
        return 2;
    }
    string exportName = args[2];
    var targetExport = FindCdoExport(asset, exportName);
    if (targetExport != null)
        exportName = targetExport.ObjectName.ToString();
    string recipeProp = RecipePropertyName(asset, exportName);
    var steps = ParsePath($"{exportName}.{recipeProp}.Ingredients");
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad export path: {args[2]}");
        return 2;
    }
    string? navError = null;
    var ingArr = Navigate(asset, steps, out navError) as ArrayPropertyData;
    if (ingArr == null && recipeProp != "ConstructionRecipe")
    {
        steps = ParsePath($"{exportName}.ConstructionRecipe.Ingredients");
        ingArr = steps == null ? null : Navigate(asset, steps, out navError) as ArrayPropertyData;
    }
    if (ingArr == null)
    {
        Console.Error.WriteLine(navError ?? $"No {recipeProp}.Ingredients array found.");
        return 4;
    }
    string sub = args[3];

    if (sub == "get")
    {
        var list = new List<object>();
        for (int i = 0; i < ingArr.Value.Length; i++)
        {
            if (ingArr.Value[i] is not StructPropertyData ing)
                continue;
            int refv = 0;
            float cnt = 0;
            foreach (var p in ing.Value)
            {
                if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData io) refv = io.Value.Index;
                else if (p.Name.ToString() == "Count" && p is FloatPropertyData fc) cnt = fc.Value;
            }
            list.Add(new
            {
                index = i,
                item_ref = refv,
                item_name = ImportName(asset, refv),
                item_path = ImportPackagePath(asset, refv),
                count = cnt,
            });
        }
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, export = args[2], ingredients = list }));
        return 0;
    }

    if (sub == "set-count")
    {
        if (args.Length < 6 || !int.TryParse(args[4], out int idx) || idx < 0 || idx >= ingArr.Value.Length
            || !float.TryParse(args[5], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float newCnt))
        {
            Console.Error.WriteLine("Usage: AOYTrade recipe <f> <ExportName> set-count <index> <count>");
            return 2;
        }
        if (ingArr.Value[idx] is not StructPropertyData ing)
        {
            Console.Error.WriteLine("Ingredient isn't a struct; cannot set count.");
            return 4;
        }
        bool set = false;
        foreach (var p in ing.Value)
            if (p.Name.ToString() == "Count" && p is FloatPropertyData fc) { fc.Value = newCnt; set = true; break; }
        if (!set)
        {
            Console.Error.WriteLine("Ingredient has no Count field.");
            return 4;
        }
        try
        {
            SaveAsset(asset, path);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
            return 1;
        }
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, command, export = args[2], index = idx, count = newCnt }));
        return 0;
    }

    if (sub == "add")
    {
        if (args.Length < 6 || !int.TryParse(args[4], out int newRef)
            || !float.TryParse(args[5], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float newCount))
        {
            Console.Error.WriteLine("Usage: AOYTrade recipe <f> <ExportName> add <item_ref> <count>");
            return 2;
        }
        if (newRef >= 0)
        {
            Console.Error.WriteLine("Ingredient item_ref must reference an import (negative).");
            return 4;
        }
        StructPropertyData? template = null;
        foreach (var el in ingArr.Value)
            if (el is StructPropertyData st) { template = st; break; }
        StructPropertyData copy;
        if (template != null)
        {
            // Clone the template row (FAQ: copy an ItemRecipeIngredient row then adjust fields).
            copy = (StructPropertyData)template.Clone();
            copy.Name = template.Name;
            copy.StructType = template.StructType;
            bool fieldsReset = false;
            foreach (var p in copy.Value)
            {
                if (p.Name.ToString() == "ItemType" && p is ObjectPropertyData cop)
                {
                    cop.Value = new FPackageIndex(newRef);
                    fieldsReset = true;
                }
                else if (p.Name.ToString() == "Count" && p is FloatPropertyData ccf)
                {
                    ccf.Value = newCount;
                    fieldsReset = true;
                }
            }
            if (!fieldsReset)
            {
                Console.Error.WriteLine("Template ingredient lacks ItemType/Count; cannot add.");
                return 4;
            }
        }
        else
        {
            // Recipes with zero ingredients have no row to clone. Build the
            // ItemRecipeIngredient row directly so the first ingredient works.
            copy = new StructPropertyData(
                new FName(asset, "Ingredients"),
                new FName(asset, "ItemRecipeIngredient"));
            copy.Value.Add(new ObjectPropertyData(new FName(asset, "ItemType"))
            {
                Value = new FPackageIndex(newRef)
            });
            copy.Value.Add(new FloatPropertyData(new FName(asset, "Count"))
            {
                Value = newCount
            });
        }
        var dst = new PropertyData[ingArr.Value.Length + 1];
        Array.Copy(ingArr.Value, dst, ingArr.Value.Length);
        dst[dst.Length - 1] = copy;
        ingArr.Value = dst;
        try
        {
            SaveAsset(asset, path);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
            return 4;
        }
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, command, export = args[2], item_ref = newRef, count = newCount }));
        return 0;
    }

    if (sub == "remove")
    {
        if (args.Length < 5 || !int.TryParse(args[4], out int ridx) || ridx < 0 || ridx >= ingArr.Value.Length)
        {
            Console.Error.WriteLine("Usage: AOYTrade recipe <f> <ExportName> remove <index>");
            return 2;
        }
        var dst = new PropertyData[ingArr.Value.Length - 1];
        for (int si = 0, di = 0; si < ingArr.Value.Length; si++)
            if (si != ridx) dst[di++] = ingArr.Value[si];
        ingArr.Value = dst;
        try
        {
            SaveAsset(asset, path);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
            return 4;
        }
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, command, export = args[2], index = ridx }));
        return 0;
    }

    Console.Error.WriteLine($"Unknown recipe subcommand: {sub}");
    return 2;
}

if (command == "ensure-int")
{
    if (args.Length < 5)
    {
        Console.Error.WriteLine("Usage: AOYTrade ensure-int <file.uasset> <ExportName> <PropName> <int>");
        return 2;
    }
    string exportName = args[2];
    string propName = args[3];
    if (!int.TryParse(args[4], out int intVal))
    {
        Console.Error.WriteLine("Value must be an integer.");
        return 2;
    }
    NormalExport? targetExport = null;
    foreach (var e in asset.Exports)
    {
        if (e is not NormalExport candidate)
            continue;
        string candidateName = candidate.ObjectName.ToString();
        if (candidateName == exportName
            || (exportName == "*" && candidateName.StartsWith("ItemCatalogData", StringComparison.Ordinal)))
        {
            targetExport = candidate;
            break;
        }
    }
    if (targetExport?.Data == null)
    {
        Console.Error.WriteLine($"No such export: {exportName}");
        return 4;
    }
    IntPropertyData? existing = null;
    foreach (var prop in targetExport.Data)
    {
        if (prop is IntPropertyData ip && ip.Name.ToString() == propName)
        {
            existing = ip;
            break;
        }
    }
    bool added = false;
    if (existing != null)
    {
        existing.Value = intVal;
    }
    else
    {
        var propNameFName = new FName(asset, propName);
        asset.AddNameReference(new FString("IntProperty"));
        targetExport.Data.Add(new IntPropertyData(propNameFName) { Value = intVal });
        added = true;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        export = exportName,
        prop = propName,
        value = intVal,
        added,
    }));
    return 0;
}

if (command == "generator-power")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade generator-power <file.uasset> <settings.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read settings: {ex.Message}");
        return 2;
    }
    if (!doc.RootElement.TryGetProperty("power_output", out var powerEl)
        || powerEl.ValueKind != System.Text.Json.JsonValueKind.Number)
    {
        Console.Error.WriteLine("power_output must be a number.");
        return 2;
    }
    float power = (float)powerEl.GetDouble();
    int changed = 0;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is FloatPropertyData fp
                && (fp.Name.ToString() == "Power Output"
                    || fp.Name.ToString() == "NetPowerOutput"))
            {
                fp.Value = power;
                changed++;
            }
        }
    }
    if (changed == 0)
    {
        Console.Error.WriteLine("No power output property found.");
        return 4;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, changed }));
    return 0;
}

if (command == "generator-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade generator-set <fuel_types.uasset> <settings.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read settings: {ex.Message}");
        return 2;
    }
    if (!doc.RootElement.TryGetProperty("fuel_items", out var itemsEl)
        || itemsEl.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("fuel_items must be an array of object paths.");
        return 2;
    }

    FPackageIndex EnsureImportLocal(string objectPath, bool itemClass = false)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException("Object path must include a package and object name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        if (itemClass && !objName.EndsWith("_C", StringComparison.Ordinal))
            objName += "_C";
        FPackageIndex EnsurePackage(string pkg)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkg, false, asset));
        }
        FPackageIndex EnsureClass(FPackageIndex packageRef, string name)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ObjectName.ToString() == name
                    && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                    && imp.OuterIndex.Index == packageRef.Index)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, name, false, asset));
        }
        return EnsureClass(EnsurePackage(pkgPath), objName);
    }

    ArrayPropertyData? targetArray = null;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ArrayPropertyData arr && arr.Name.ToString() == "ItemTypes")
            {
                targetArray = arr;
                break;
            }
        }
        if (targetArray != null) break;
    }
    if (targetArray == null)
    {
        Console.Error.WriteLine("No ItemTypes array found.");
        return 4;
    }

    var rows = new List<PropertyData>();
    foreach (var item in itemsEl.EnumerateArray())
    {
        string objectPath = item.GetString() ?? "";
        if (objectPath.Length == 0) continue;
        try
        {
            rows.Add(new ObjectPropertyData(new FName(asset, "ItemTypes"))
            {
                Value = EnsureImportLocal(objectPath, true)
            });
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Could not import {objectPath}: {ex.Message}");
            return 4;
        }
    }
    targetArray.Value = rows.ToArray();
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, fuel_items = rows.Count }));
    return 0;
}

if (command == "mission-build")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade mission-build <template.uasset> <missions.json> <output.uasset>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read missions: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Mission plan must contain a missions array.");
        return 2;
    }
    ArrayPropertyData? missionsArray = null;
    NormalExport? missionExport = null;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ArrayPropertyData arr && prop.Name.ToString() == "MissionsData")
            {
                missionsArray = arr;
                missionExport = exp;
                break;
            }
        }
        if (missionsArray != null) break;
    }
    if (missionsArray == null)
    {
        Console.Error.WriteLine("No MissionsData array found in the template.");
        return 4;
    }
    StructPropertyData? missionTemplate = missionsArray.Value.OfType<StructPropertyData>().FirstOrDefault();
    StructPropertyData? objectiveTemplate = missionTemplate?.Value
        .OfType<ArrayPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == "Objectives")?
        .Value.OfType<StructPropertyData>().FirstOrDefault();
    PropertyData? rewardKeyTemplate = null;
    PropertyData? rewardValueTemplate = null;
    var rewardMapTemplate = missionTemplate?.Value.OfType<MapPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == "Rewards");
    if (rewardMapTemplate != null && rewardMapTemplate.Value.Count == 0)
    {
        foreach (var candidate in missionsArray.Value.OfType<StructPropertyData>())
        {
            var candidateMap = candidate.Value.OfType<MapPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "Rewards");
            if (candidateMap != null && candidateMap.Value.Count > 0)
            {
                rewardMapTemplate = candidateMap;
                break;
            }
        }
    }
    if (rewardMapTemplate != null)
    {
        foreach (var kv in rewardMapTemplate.Value)
        {
            rewardKeyTemplate = kv.Key;
            rewardValueTemplate = kv.Value;
            break;
        }
    }

    FPackageIndex EnsureImportLocal(string objectPath, bool itemClass = false)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2) throw new ArgumentException("Object path needs a package and name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        if (itemClass && !objName.EndsWith("_C", StringComparison.Ordinal))
            objName += "_C";
        FPackageIndex EnsurePackage(string pkg)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkg, false, asset));
        }
        FPackageIndex EnsureClass(FPackageIndex packageRef, string name)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ObjectName.ToString() == name
                    && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                    && imp.OuterIndex.Index == packageRef.Index)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, name, false, asset));
        }
        return EnsureClass(EnsurePackage(pkgPath), objName);
    }

    FPackageIndex EnsureTextureImport(string objectPath)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException("Object path must include a package and object name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        FPackageIndex EnsurePackage(string pkg)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkg, false, asset));
        }
        FPackageIndex packageRef = EnsurePackage(pkgPath);
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ObjectName.ToString() == objName
                && imp.ClassName?.ToString() == "Texture2D"
                && imp.OuterIndex.Index == packageRef.Index)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/Engine",
            "Texture2D", packageRef, objName, false, asset));
    }

    PropertyData? FindProp(StructPropertyData mission, string name)
        => mission.Value.FirstOrDefault(p => p.Name.ToString() == name);

    void SetLiteralText(TextPropertyData prop, string text)
    {
        prop.HistoryType = TextHistoryType.None;
        prop.Value = null;
        prop.CultureInvariantString = StoredText(text);
    }

    var nextMap = new Dictionary<string, List<string>>(StringComparer.Ordinal);
    foreach (var scan in doc.RootElement.EnumerateArray())
    {
        string scanId = scan.TryGetProperty("id", out var sid) ? (sid.GetString() ?? "") : "";
        if (scan.TryGetProperty("dependencies", out var sdeps)
            && sdeps.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var dep in sdeps.EnumerateArray())
            {
                string depId = dep.GetString() ?? "";
                if (depId.Length == 0 || scanId.Length == 0) continue;
                if (!nextMap.TryGetValue(depId, out var list))
                {
                    list = new List<string>();
                    nextMap[depId] = list;
                }
                list.Add(scanId);
            }
        }
    }

    var built = new List<PropertyData>();
    foreach (var entry in doc.RootElement.EnumerateArray())
    {
        if (missionTemplate == null)
        {
            Console.Error.WriteLine("No mission template found.");
            return 4;
        }
        var mission = (StructPropertyData)missionTemplate.Clone();
        mission.Name = missionTemplate.Name;
        mission.StructType = missionTemplate.StructType;
        string mid = entry.TryGetProperty("id", out var idEl) ? (idEl.GetString() ?? "") : "";
        string title = entry.TryGetProperty("title", out var tEl) ? (tEl.GetString() ?? "") : "";
        string desc = entry.TryGetProperty("description", out var dEl) ? (dEl.GetString() ?? "") : "";
        string cat = entry.TryGetProperty("category", out var cEl) ? (cEl.GetString() ?? "Crafting") : "Crafting";
        string icon = entry.TryGetProperty("icon", out var iEl) ? (iEl.GetString() ?? "") : "";
        int priority = entry.TryGetProperty("priority", out var pEl) ? pEl.GetInt32() : 1000;
        if (FindProp(mission, "MissionId") is NamePropertyData midProp)
            midProp.Value = new FName(asset, mid);
        if (FindProp(mission, "MissionCatagory") is NamePropertyData catProp)
            catProp.Value = new FName(asset, cat);
        if (title.Length > 0 && FindProp(mission, "Title") is TextPropertyData titleProp)
            SetLiteralText(titleProp, title);
        if (desc.Length > 0 && FindProp(mission, "Decription") is TextPropertyData descProp)
            SetLiteralText(descProp, desc);
        if (FindProp(mission, "MissionLogPriority") is IntPropertyData priProp)
            priProp.Value = priority;
        bool autoActivate = !entry.TryGetProperty("auto_activate", out var aaEl)
            || aaEl.ValueKind != System.Text.Json.JsonValueKind.False;
        if (FindProp(mission, "bAutoActivate") is BoolPropertyData aaProp)
            aaProp.Value = autoActivate;
        if (icon.Length > 0 && FindProp(mission, "NotificationIcon") is ObjectPropertyData iconProp)
        {
            try { iconProp.Value = EnsureTextureImport(icon); }
            catch (Exception ex) { Console.Error.WriteLine($"Icon import failed: {ex.Message}"); }
        }
        if (FindProp(mission, "PrerequisitMissions") is ArrayPropertyData prereq)
        {
            var reqs = new List<PropertyData>();
            if (entry.TryGetProperty("dependencies", out var depsEl)
                && depsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
            {
                foreach (var dep in depsEl.EnumerateArray())
                {
                    string depId = dep.GetString() ?? "";
                    if (depId.Length == 0) continue;
                    reqs.Add(new NamePropertyData(new FName(asset, "PrerequisitMissions"))
                    {
                        Value = new FName(asset, depId)
                    });
                }
            }
            prereq.Value = reqs.ToArray();
        }
        if (FindProp(mission, "NextMissions") is ArrayPropertyData nextArr)
        {
            var nexts = new List<PropertyData>();
            if (nextMap.TryGetValue(mid, out var nextIds))
            {
                foreach (var nextId in nextIds)
                {
                    nexts.Add(new NamePropertyData(new FName(asset, "NextMissions"))
                    {
                        Value = new FName(asset, nextId)
                    });
                }
            }
            nextArr.Value = nexts.ToArray();
        }
        if (FindProp(mission, "Objectives") is ArrayPropertyData objs && objectiveTemplate != null)
        {
            var rows = new List<PropertyData>();
            if (entry.TryGetProperty("tasks", out var tasksEl)
                && tasksEl.ValueKind == System.Text.Json.JsonValueKind.Array)
            {
                foreach (var task in tasksEl.EnumerateArray())
                {
                    var obj = (StructPropertyData)objectiveTemplate.Clone();
                    obj.Name = objectiveTemplate.Name;
                    obj.StructType = objectiveTemplate.StructType;
                    if (FindProp(obj, "Description") is TextPropertyData td)
                        SetLiteralText(td, task.TryGetProperty("description", out var tdEl)
                            ? (tdEl.GetString() ?? "") : "");
                    if (FindProp(obj, "Value") is FloatPropertyData fv)
                        fv.Value = task.TryGetProperty("value", out var fvEl)
                            ? (float)fvEl.GetDouble() : 1.0f;
                    if (FindProp(obj, "StartingValue") is FloatPropertyData sv)
                        sv.Value = 0;
                    string objType = task.TryGetProperty("objective_type", out var ot)
                        ? (ot.GetString() ?? "") : "EAstroMissionObjectiveType::ItemPickedUp";
                    if (objType.Length > 0 && FindProp(obj, "ObjectiveType") is EnumPropertyData oe)
                        oe.Value = new FName(asset, objType);
                    string taskPlanet = task.TryGetProperty("planet", out var tp)
                        ? (tp.GetString() ?? "") : "";
                    if (FindProp(obj, "Planet") is EnumPropertyData planetProp)
                        planetProp.Value = new FName(asset, taskPlanet.Length > 0
                            ? taskPlanet : "EPlanetIdentifier::None");
                    string taskItem = task.TryGetProperty("item_path", out var ti)
                        ? (ti.GetString() ?? "") : "";
                    if (FindProp(obj, "TargetType") is ArrayPropertyData targets)
                    {
                        var targetItems = new List<PropertyData>();
                        if (taskItem.Length > 0)
                        {
                            try
                            {
                                targetItems.Add(new ObjectPropertyData(
                                    new FName(asset, "TargetType"))
                                {
                                    Value = EnsureImportLocal(taskItem, true)
                                });
                            }
                            catch (Exception ex)
                            {
                                Console.Error.WriteLine($"Task item import failed: {ex.Message}");
                            }
                        }
                        targets.Value = targetItems.ToArray();
                    }
                    rows.Add(obj);
                }
            }
            objs.Value = rows.ToArray();
        }
        if (FindProp(mission, "Rewards") is MapPropertyData rewardMap)
        {
            rewardMap.Value.Clear();
            if (rewardKeyTemplate != null && rewardValueTemplate != null
                && entry.TryGetProperty("rewards", out var rewardsEl)
                && rewardsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
            {
                foreach (var reward in rewardsEl.EnumerateArray())
                {
                    string itemPath = reward.TryGetProperty("item_path", out var ip)
                        ? (ip.GetString() ?? "") : "";
                    if (itemPath.Length == 0) continue;
                    int count = reward.TryGetProperty("count", out var ce)
                        ? ce.GetInt32() : 1;
                    var key = (ObjectPropertyData)rewardKeyTemplate.Clone();
                    key.Value = EnsureImportLocal(itemPath, true);
                    var val = (IntPropertyData)rewardValueTemplate.Clone();
                    val.Value = count;
                    rewardMap.Value.Add(key, val);
                }
            }
        }
        built.Add(mission);
    }
    missionsArray.Value = built.ToArray();
    string output = Path.GetFullPath(args[3]);
    string outputStem = Path.GetFileNameWithoutExtension(output);
    if (missionExport != null && outputStem.Length > 0)
        missionExport.ObjectName = new FName(asset, outputStem);
    try
    {
        Directory.CreateDirectory(Path.GetDirectoryName(output) ?? ".");
        SaveAsset(asset, output);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = output, missions = built.Count,
    }));
    return 0;
}

if (command == "mission-register")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine("Usage: AOYTrade mission-register <db.uasset> <mission_asset_path> <output.uasset>");
        return 2;
    }
    string missionPath = args[2].Replace('\\', '/');
    string missionName = missionPath.TrimEnd('/').Split('/')[^1];
    string missionPkg = "/" + string.Join('/', missionPath.Trim('/').Split('/').SkipLast(1));
    MapPropertyData? chainMap = null;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is MapPropertyData mp && prop.Name.ToString() == "PSActivityMissionChainData")
            {
                chainMap = mp;
                break;
            }
        }
        if (chainMap != null) break;
    }
    if (chainMap == null)
    {
        Console.Error.WriteLine("No PSActivityMissionChainData map found.");
        return 4;
    }
    StructPropertyData? baseStruct = null;
    foreach (var kv in chainMap.Value)
    {
        string key = kv.Key is EnumPropertyData en ? en.Value.ToString() : "";
        if (key == "EAstroPSActivity::BaseMissionChain" && kv.Value is StructPropertyData sv)
        {
            baseStruct = sv;
            break;
        }
    }
    if (baseStruct == null)
    {
        Console.Error.WriteLine("BaseMissionChain entry not found.");
        return 4;
    }
    SetPropertyData? chains = null;
    foreach (var field in baseStruct.Value)
    {
        if (field is SetPropertyData set && field.Name.ToString() == "MissionChains")
        {
            chains = set;
            break;
        }
    }
    if (chains == null)
    {
        Console.Error.WriteLine("MissionChains set not found.");
        return 4;
    }
    FPackageIndex EnsurePackage(string pkg)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/CoreUObject", "Package",
            new FPackageIndex(0), pkg, false, asset));
    }
    FPackageIndex packageRef = EnsurePackage(missionPkg);
    FPackageIndex objectRef = new FPackageIndex(0);
    for (int i = 0; i < asset.Imports.Count; i++)
    {
        var imp = asset.Imports[i];
        if (imp.ObjectName.ToString() == missionName
            && imp.ClassName?.ToString() == "AstroMissionDataAsset"
            && imp.OuterIndex.Index == packageRef.Index)
        {
            objectRef = new FPackageIndex(-i - 1);
            break;
        }
    }
    if (objectRef.Index == 0)
    {
        objectRef = asset.AddImport(new Import("/Script/Astro",
            "AstroMissionDataAsset", packageRef, missionName, false, asset));
    }
    var items = chains.Value.ToList();
    bool exists = items.OfType<ObjectPropertyData>().Any(o => o.Value.Index == objectRef.Index);
    if (!exists)
    {
        items.Add(new ObjectPropertyData(new FName(asset, "MissionChains"))
        {
            Value = objectRef
        });
    }
    chains.Value = items.ToArray();
    string output = Path.GetFullPath(args[3]);
    try
    {
        Directory.CreateDirectory(Path.GetDirectoryName(output) ?? ".");
        SaveAsset(asset, output);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = output, mission = missionPkg + "/" + missionName, registered = !exists,
    }));
    return 0;
}

if (command == "plant-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade plant-set <file.uasset> <settings.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read settings: {ex.Message}");
        return 2;
    }
    var rootEl = doc.RootElement;

    FPackageIndex EnsureImportLocal(string objectPath, bool itemClass = false)
    {
        var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException("Object path must include a package and object name.");
        string objName = bits[^1];
        string pkgPath = bits[^2] == objName
            ? "/" + string.Join('/', bits[..^1]) : objectPath;
        if (itemClass && !objName.EndsWith("_C", StringComparison.Ordinal))
            objName += "_C";
        FPackageIndex EnsurePackage(string pkg)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/CoreUObject", "Package",
                new FPackageIndex(0), pkg, false, asset));
        }
        FPackageIndex EnsureClass(FPackageIndex packageRef, string name)
        {
            for (int i = 0; i < asset.Imports.Count; i++)
            {
                var imp = asset.Imports[i];
                if (imp.ObjectName.ToString() == name
                    && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                    && imp.OuterIndex.Index == packageRef.Index)
                    return new FPackageIndex(-i - 1);
            }
            return asset.AddImport(new Import("/Script/Engine",
                "BlueprintGeneratedClass", packageRef, name, false, asset));
        }
        return EnsureClass(EnsurePackage(pkgPath), objName);
    }

    int changed = 0;

    void SetNamedFloat(string name, float value)
    {
        foreach (var exp in asset.Exports.OfType<NormalExport>())
        {
            if (exp.Data == null) continue;
            foreach (var prop in exp.Data)
            {
                if (prop is FloatPropertyData fp && fp.Name.ToString() == name)
                {
                    fp.Value = value;
                    changed++;
                    return;
                }
            }
        }
    }

    if (rootEl.TryGetProperty("growth_rate", out var growthEl)
        && growthEl.ValueKind == System.Text.Json.JsonValueKind.Number)
        SetNamedFloat("Growth Rate", (float)growthEl.GetDouble());
    if (rootEl.TryGetProperty("production_rate", out var productionEl)
        && productionEl.ValueKind == System.Text.Json.JsonValueKind.Number)
        SetNamedFloat("ResourceProductionRate", (float)productionEl.GetDouble());

    if (rootEl.TryGetProperty("seed_drop_count", out var seedEl)
        && seedEl.ValueKind == System.Text.Json.JsonValueKind.Object)
    {
        var seedMap = FindMapNamed(asset, "SeedDropCount");
        if (seedMap != null)
        {
            foreach (var stage in seedEl.EnumerateObject())
            {
                foreach (var kv in seedMap.Value)
                {
                    string stageName = kv.Key is EnumPropertyData en ? en.Value.ToString() : "";
                    if (stageName == stage.Name && kv.Value is IntPropertyData ic)
                    {
                        ic.Value = stage.Value.GetInt32();
                        changed++;
                        break;
                    }
                }
            }
        }
    }

    if (rootEl.TryGetProperty("drops", out var dropsEl)
        && dropsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
    {
        var dropMap = FindMapNamed(asset, "ResourcesToDrop");
        if (dropMap == null)
        {
            Console.Error.WriteLine("No ResourcesToDrop map found.");
            return 4;
        }
        foreach (var stage in dropsEl.EnumerateArray())
        {
            string stageName = stage.TryGetProperty("stage", out var sn) ? (sn.GetString() ?? "") : "";
            if (stageName.Length == 0) continue;
            foreach (var kv in dropMap.Value)
            {
                string found = kv.Key is EnumPropertyData en ? en.Value.ToString() : "";
                if (found != stageName || kv.Value is not StructPropertyData sv)
                    continue;
                ArrayPropertyData? arr = null;
                foreach (var field in sv.Value)
                {
                    if (field is ArrayPropertyData candidate
                        && candidate.Name.ToString() == "PlantDropList")
                    {
                        arr = candidate;
                        break;
                    }
                }
                if (arr == null) continue;
                StructPropertyData? template = arr.Value.OfType<StructPropertyData>().FirstOrDefault();
                var rows = new List<PropertyData>();
                if (stage.TryGetProperty("items", out var itemsEl)
                    && itemsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
                {
                    foreach (var item in itemsEl.EnumerateArray())
                    {
                        string objectPath = item.TryGetProperty("object_path", out var op)
                            ? (op.GetString() ?? "") : "";
                        float chance = item.TryGetProperty("chance", out var ce)
                            ? (float)ce.GetDouble() : 1.0f;
                        if (objectPath.Length == 0) continue;
                        int itemRef;
                        try
                        {
                            itemRef = EnsureImportLocal(objectPath, true).Index;
                        }
                        catch (Exception ex)
                        {
                            Console.Error.WriteLine($"Could not import {objectPath}: {ex.Message}");
                            return 4;
                        }
                        StructPropertyData row;
                        if (template != null)
                        {
                            row = (StructPropertyData)template.Clone();
                            row.Name = template.Name;
                            row.StructType = template.StructType;
                            foreach (var p in row.Value)
                            {
                                if (p.Name.ToString() == "ItemToDrop" && p is ObjectPropertyData o)
                                    o.Value = new FPackageIndex(itemRef);
                                else if (p.Name.ToString() == "DropChance" && p is FloatPropertyData fc)
                                    fc.Value = chance;
                            }
                        }
                        else
                        {
                            row = new StructPropertyData(
                                new FName(asset, "PlantDropList"),
                                new FName(asset, "PlantDropData"));
                            row.Value.Add(new ObjectPropertyData(new FName(asset, "ItemToDrop"))
                            {
                                Value = new FPackageIndex(itemRef)
                            });
                            row.Value.Add(new FloatPropertyData(new FName(asset, "DropChance"))
                            {
                                Value = chance
                            });
                        }
                        rows.Add(row);
                    }
                }
                arr.Value = rows.ToArray();
                changed++;
                break;
            }
        }
    }

    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, changed }));
    return 0;
}

if (command == "add-import")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade add-import <file.uasset> <object_path>");
        return 2;
    }
    string objPath = args[2];
    var bits = objPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
    if (bits.Length < 2)
    {
        Console.Error.WriteLine("Object path must include at least a package and object name.");
        return 2;
    }
    string objName = bits[^1];
    string pkgPath = bits[^2] == objName ? "/" + string.Join('/', bits[..^1]) : objPath;
    for (int i = 0; i < asset.Imports.Count; i++)
    {
        string imported = ImportObjectPath(asset, -i - 1);
        if (string.Equals(imported, objPath, StringComparison.OrdinalIgnoreCase))
        {
            Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
            {
                file = path, object_path = objPath, item_ref = -i - 1, added = false,
            }));
            return 0;
        }
    }
    FPackageIndex EnsurePackage(string pkg)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ClassName?.ToString() == "Package" && imp.ObjectName.ToString() == pkg)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/CoreUObject", "Package", new FPackageIndex(0), pkg, false, asset));
    }
    FPackageIndex EnsureClass(FPackageIndex packageRef, string name)
    {
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ObjectName.ToString() == name
                && imp.ClassName?.ToString() == "BlueprintGeneratedClass"
                && imp.OuterIndex.Index == packageRef.Index)
                return new FPackageIndex(-i - 1);
        }
        return asset.AddImport(new Import("/Script/Engine", "BlueprintGeneratedClass", packageRef, name, false, asset));
    }
    var pkgRef = EnsurePackage(pkgPath);
    string itemClassName = objName.EndsWith("_C", StringComparison.Ordinal)
        ? objName : objName + "_C";
    var clsRef = EnsureClass(pkgRef, itemClassName);
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, object_path = objPath, item_ref = clsRef.Index, added = true,
    }));
    return 0;
}

if (command == "item-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade item-set <file.uasset> <settings.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try { doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2])); }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read item settings: {ex.Message}");
        return 2;
    }
    if (doc.RootElement.ValueKind != System.Text.Json.JsonValueKind.Object)
    {
        Console.Error.WriteLine("Item settings must be a JSON object.");
        return 2;
    }
    var settings = doc.RootElement;
    var itemExport = FindItemPropertiesExport(asset);
    if (itemExport?.Data == null)
    {
        Console.Error.WriteLine("No item properties export found in this asset.");
        return 4;
    }
    var catalogExport = FindItemCatalogExport(asset);
    bool changed = false;

    void SetText(string propName, string text)
    {
        var prop = FindItemProp(itemExport, propName) as TextPropertyData;
        if (prop == null)
        {
            prop = new TextPropertyData(new FName(asset, propName));
            itemExport.Data.Add(prop);
        }
        SetTextLiteral(prop, text);
        changed = true;
    }

    void SetBool(NormalExport target, string propName, bool value)
    {
        var prop = FindItemProp(target, propName) as BoolPropertyData;
        if (prop == null)
        {
            prop = new BoolPropertyData(new FName(asset, propName));
            target.Data.Add(prop);
        }
        prop.Value = value;
        changed = true;
    }

    void SetInt(NormalExport target, string propName, int value)
    {
        var prop = FindItemProp(target, propName) as IntPropertyData;
        if (prop == null)
        {
            prop = new IntPropertyData(new FName(asset, propName));
            target.Data.Add(prop);
        }
        prop.Value = value;
        changed = true;
    }

    void SetObject(NormalExport target, string propName, string? objectPath,
                   string className, string classPackage)
    {
        var prop = FindItemProp(target, propName) as ObjectPropertyData;
        if (prop == null)
        {
            prop = new ObjectPropertyData(new FName(asset, propName));
            target.Data.Add(prop);
        }
        prop.Value = string.IsNullOrWhiteSpace(objectPath)
            ? new FPackageIndex(0)
            : EnsureAssetImport(asset, objectPath, className, classPackage);
        // The game must have it loaded before it reads this item.
        AddPreloadDep(target.CreateBeforeSerializationDependencies, prop.Value);
        changed = true;
    }

    string? ReadObjectPath(System.Text.Json.JsonElement el)
    {
        if (el.ValueKind == System.Text.Json.JsonValueKind.Null) return null;
        if (el.ValueKind != System.Text.Json.JsonValueKind.String) return null;
        string value = el.GetString() ?? "";
        return value.Length > 0 ? value : null;
    }

    if (settings.TryGetProperty("name", out var nameEl)
        && nameEl.ValueKind == System.Text.Json.JsonValueKind.String)
        SetText("Name", nameEl.GetString() ?? "");
    if (settings.TryGetProperty("description", out var descEl)
        && descEl.ValueKind == System.Text.Json.JsonValueKind.String)
        SetText("Description", descEl.GetString() ?? "");
    if (settings.TryGetProperty("square_icon_background", out var squareEl)
        && (squareEl.ValueKind == System.Text.Json.JsonValueKind.True
            || squareEl.ValueKind == System.Text.Json.JsonValueKind.False))
        SetBool(itemExport, "UseSquareIconBackground", squareEl.GetBoolean());
    if (settings.TryGetProperty("icon", out var iconEl))
        SetObject(itemExport, "WidgetIcon", ReadObjectPath(iconEl),
                  "Texture2D", "/Script/Engine");
    if (settings.TryGetProperty("crate_icon", out _)
        && settings.TryGetProperty("icon", out var crateEl))
        SetObject(itemExport, "CrateOverlayTexture", ReadObjectPath(crateEl),
                  "Texture2D", "/Script/Engine");

    bool needsCatalog = settings.TryGetProperty("category", out _)
                        || settings.TryGetProperty("category_sequence", out _)
                        || settings.TryGetProperty("variation_sequence", out _)
                        || settings.TryGetProperty("catalog_mesh", out _)
                        || settings.TryGetProperty("base_item", out _)
                        || settings.TryGetProperty("standalone", out _);
    if (needsCatalog && catalogExport?.Data == null)
    {
        Console.Error.WriteLine("This item has no catalog data export.");
        return 4;
    }
    if (catalogExport?.Data != null)
    {
        if (settings.TryGetProperty("category", out var categoryEl))
            SetObject(catalogExport, "Category", ReadObjectPath(categoryEl),
                      "ItemCatalogCategoryDefinition", "/Script/Astro");
        if (settings.TryGetProperty("base_item", out var baseEl))
        {
            // The item whose catalog row this one is in; null leads its own.
            string? baseItem = ReadObjectPath(baseEl);
            if (FindItemProp(catalogExport, "BaseItemType")
                is not ObjectPropertyData baseProp)
            {
                baseProp = new ObjectPropertyData(
                    new FName(asset, "BaseItemType"));
                catalogExport.Data.Add(baseProp);
            }
            baseProp.Value = baseItem == null
                ? new FPackageIndex(0)
                : EnsureBlueprintClassImport(asset, baseItem);
            SetBool(catalogExport, "bIsBaseItem", baseItem == null);
        }
        if (settings.TryGetProperty("side", out var sideEl))
        {
            if (FindItemProp(catalogExport, "VariantType")
                is not EnumPropertyData sideProp)
            {
                asset.AddNameReference(new FString("EnumProperty"));
                sideProp = new EnumPropertyData(new FName(asset, "VariantType"));
                catalogExport.Data.Add(sideProp);
            }
            sideProp.EnumType = new FName(asset, "EItemVariantType");
            sideProp.Value = new FName(asset, "EItemVariantType::"
                + (sideEl.GetString() == "left" ? "Pioneer" : "Engineer"));
            changed = true;
        }
        if (settings.TryGetProperty("category_sequence", out var categorySeqEl)
            && categorySeqEl.TryGetInt32(out int categorySeq))
            SetInt(catalogExport, "CategorySequenceNumber", categorySeq);
        if (settings.TryGetProperty("variation_sequence", out var variationSeqEl)
            && variationSeqEl.TryGetInt32(out int variationSeq))
            SetInt(catalogExport, "VariationSequenceNumber", variationSeq);
        if (settings.TryGetProperty("catalog_mesh", out var meshEl))
            SetObject(catalogExport, "CatalogMesh", ReadObjectPath(meshEl),
                      "StaticMesh", "/Script/Engine");
        if (settings.TryGetProperty("standalone", out var standaloneEl)
            && standaloneEl.ValueKind == System.Text.Json.JsonValueKind.True)
        {
            // A clone of a variant item (for example a canister) stays hidden
            // inside its base item's variant list. Dropping the variant links
            // makes the new item its own catalog entry.
            foreach (var variantName in new[]
                     { "BaseItemType", "bIsBaseItem", "VariantType" })
            {
                var variantProp = FindItemProp(catalogExport, variantName);
                if (variantProp != null)
                {
                    catalogExport.Data.Remove(variantProp);
                    changed = true;
                }
            }
        }
    }

    if (!changed)
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path, changed = false,
        }));
        return 0;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, changed = true,
    }));
    return 0;
}

if (command == "item-clone")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade item-clone <file.uasset> <NewClassName>");
        return 2;
    }
    string newClass = args[2].Trim();
    if (newClass.Length == 0 || newClass.EndsWith("_C", StringComparison.Ordinal))
    {
        Console.Error.WriteLine("New class name must not be empty or end in _C.");
        return 2;
    }
    var classExport = asset.Exports.OfType<ClassExport>().FirstOrDefault();
    if (classExport == null)
    {
        Console.Error.WriteLine("No class export found; this is not a blueprinted asset.");
        return 4;
    }
    string oldClassName = classExport.ObjectName.ToString();
    if (!oldClassName.EndsWith("_C", StringComparison.Ordinal))
    {
        Console.Error.WriteLine($"Unexpected class export name: {oldClassName}");
        return 4;
    }
    string oldBase = oldClassName[..^2];
    classExport.ObjectName = new FName(asset, newClass + "_C");
    var renamed = new List<string> { oldClassName, newClass + "_C" };
    foreach (var exp in asset.Exports)
    {
        string name = exp.ObjectName.ToString();
        string? replacement = name switch
        {
            var n when n == "Default__" + oldClassName
                => "Default__" + newClass + "_C",
            var n when n == oldBase => newClass,
            _ => null,
        };
        if (replacement == null) continue;
        exp.ObjectName = new FName(asset, replacement);
        renamed.Add(name);
        renamed.Add(replacement);
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, old_class = oldClassName, new_class = newClass + "_C",
        renames = renamed.Count / 2,
    }));
    return 0;
}

if (command == "item-list-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade item-list-set <file.uasset> <items.json>");
        return 2;
    }
    var listDefaults = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
        e.ObjectName.ToString().StartsWith("Default__", StringComparison.Ordinal));
    if (listDefaults == null)
    {
        Console.Error.WriteLine("This is not an item list.");
        return 4;
    }
    var listed = System.Text.Json.JsonSerializer.Deserialize<string[]>(
        File.ReadAllText(args[2])) ?? Array.Empty<string>();
    foreach (string text in new[] { "ItemTypes", "ArrayProperty",
                 "ObjectProperty" })
        asset.AddNameReference(new FString(text));
    listDefaults.Data ??= new List<PropertyData>();
    var held = listDefaults.Data.OfType<ArrayPropertyData>().FirstOrDefault(p =>
        p.Name.ToString() == "ItemTypes");
    foreach (var old in held?.Value.OfType<ObjectPropertyData>()
                 ?? Enumerable.Empty<ObjectPropertyData>())
        listDefaults.CreateBeforeSerializationDependencies
            .RemoveAll(d => d.Index == old.Value.Index);
    if (held == null)
    {
        held = new ArrayPropertyData(new FName(asset, "ItemTypes"));
        listDefaults.Data.Add(held);
    }
    held.ArrayType = new FName(asset, "ObjectProperty");
    var itemRefs = listed.Select(item => EnsureBlueprintClassImport(asset, item))
        .ToList();
    held.Value = itemRefs.Select(item => (PropertyData)new ObjectPropertyData(
        new FName(asset, "ItemTypes")) { Value = item }).ToArray();
    foreach (var item in itemRefs)
        AddPreloadDep(listDefaults.CreateBeforeSerializationDependencies, item);
    SaveAsset(asset, path);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, count = listed.Length,
    }));
    return 0;
}

if (command == "array-add-ref")
{
    if (args.Length < 5)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade array-add-ref <file.uasset> <ExportName.Prop> "
            + "<object_path> <class_package> <class_name>");
        return 2;
    }
    var steps = ParsePath(args[2]);
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    if (Navigate(asset, steps, out string? navError) is not ArrayPropertyData arr)
    {
        Console.Error.WriteLine(navError ?? $"No such array property: {args[2]}");
        return 4;
    }
    FPackageIndex importRef;
    try
    {
        importRef = EnsureAssetImport(asset, args[3], args[5], args[4]);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not add import: {ex.Message}");
        return 2;
    }
    foreach (var element in arr.Value)
    {
        if (element is ObjectPropertyData existing
            && existing.Value.Index == importRef.Index)
        {
            Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
            {
                file = path, added = false, already_present = true, count = arr.Value.Length,
            }));
            return 0;
        }
    }
    arr.Value = arr.Value.Append(new ObjectPropertyData(new FName(asset, "None"))
    {
        Value = importRef,
    }).ToArray();
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, added = true, count = arr.Value.Length,
    }));
    return 0;
}

if (command == "array-clear")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade array-clear <file.uasset> <ExportName.Prop.Sub...>");
        return 2;
    }
    var clrSteps = ParsePath(args[2]);
    if (clrSteps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    if (Navigate(asset, clrSteps, out string? clrError) is not ArrayPropertyData clrArr)
    {
        Console.Error.WriteLine(clrError ?? $"No such array property: {args[2]}");
        return 4;
    }
    int before = clrArr.Value.Length;
    clrArr.Value = Array.Empty<PropertyData>();
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, path = args[2], cleared = true, removed = before,
    }));
    return 0;
}

if (command == "bp-add-child-slots")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade bp-add-child-slots <file.uasset> <slots.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read slots: {ex.Message}");
        return 2;
    }
    var settings = doc.RootElement;
    if (settings.ValueKind != System.Text.Json.JsonValueKind.Object
        || !settings.TryGetProperty("slots", out var slotsEl)
        || slotsEl.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine("Slots JSON must be an object with a 'slots' array.");
        return 2;
    }

    ClassExport? classExport = null;
    if (settings.TryGetProperty("class_export", out var classEl)
        && classEl.ValueKind == System.Text.Json.JsonValueKind.String)
    {
        classExport = asset.Exports.OfType<ClassExport>()
            .FirstOrDefault(e => e.ObjectName.ToString() == classEl.GetString());
    }
    classExport ??= asset.Exports.OfType<ClassExport>().FirstOrDefault();
    if (classExport == null)
    {
        Console.Error.WriteLine("No class export found; this is not a blueprinted asset.");
        return 4;
    }
    int classIndex = asset.Exports.IndexOf(classExport) + 1;

    var scs = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
            e.ObjectName.ToString().StartsWith("SimpleConstructionScript", StringComparison.Ordinal)
            && e.OuterIndex.Index == classIndex)
        ?? asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
            e.ObjectName.ToString().StartsWith("SimpleConstructionScript", StringComparison.Ordinal));
    if (scs == null)
    {
        Console.Error.WriteLine("No SimpleConstructionScript export found.");
        return 4;
    }
    int scsIndex = asset.Exports.IndexOf(scs) + 1;
    scs.Data ??= new List<PropertyData>();

    string parentName = "Root";
    if (settings.TryGetProperty("parent", out var parentEl)
        && parentEl.ValueKind == System.Text.Json.JsonValueKind.String
        && (parentEl.GetString() ?? "").Length > 0)
        parentName = parentEl.GetString()!;
    bool parentNative = true;
    if (settings.TryGetProperty("native", out var parentNativeEl)
        && (parentNativeEl.ValueKind == System.Text.Json.JsonValueKind.True
            || parentNativeEl.ValueKind == System.Text.Json.JsonValueKind.False))
        parentNative = parentNativeEl.GetBoolean();

    string slotPackage = "/Game/Slots/PowerSlot_Body_Drilled";
    if (settings.TryGetProperty("slot_class", out var slotClassEl)
        && slotClassEl.ValueKind == System.Text.Json.JsonValueKind.String
        && (slotClassEl.GetString() ?? "").Length > 0)
        slotPackage = slotClassEl.GetString()!;

    var childSlotClass = EnsureAssetImport(asset, "/Script/Astro/ChildSlotComponent",
        "Class", "/Script/CoreUObject");
    var scsNodeClass = EnsureAssetImport(asset, "/Script/Engine/SCS_Node",
        "Class", "/Script/CoreUObject");
    FPackageIndex slotClassRef;
    try
    {
        slotClassRef = EnsureBlueprintClassImport(asset, slotPackage);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not import slot class: {ex.Message}");
        return 2;
    }

    var usedVariables = new HashSet<string>(StringComparer.Ordinal);
    var usedExports = new HashSet<string>(
        asset.Exports.Select(e => e.ObjectName.ToString()), StringComparer.Ordinal);
    var usedGuids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    foreach (var e in asset.Exports.OfType<NormalExport>())
    {
        if (e.Data == null) continue;
        bool isNode = e.OuterIndex.Index == scsIndex
            || e.ObjectName.ToString().StartsWith("SCS_Node_", StringComparison.Ordinal);
        if (!isNode) continue;
        foreach (var p in e.Data)
        {
            if (p is NamePropertyData np && p.Name.ToString() == "InternalVariableName")
                usedVariables.Add(np.Value.ToString());
            else if (p is StructPropertyData sp && p.Name.ToString() == "VariableGuid")
            {
                var g = sp.Value.OfType<GuidPropertyData>().FirstOrDefault();
                if (g != null) usedGuids.Add(g.Value.ToString());
            }
        }
    }

    string NextNodeExportName()
    {
        int n = 0;
        while (usedExports.Contains($"SCS_Node_{n}") || usedExports.Contains($"SCS_Node{n}"))
            n++;
        string chosen = $"SCS_Node_{n}";
        usedExports.Add(chosen);
        return chosen;
    }

    string NextVariableName(string desired)
    {
        string cleaned = System.Text.RegularExpressions.Regex.Replace(
            desired ?? "", "[^A-Za-z0-9_]", "_").Trim('_');
        if (cleaned.Length == 0) cleaned = "PowerInput";
        if (char.IsDigit(cleaned[0])) cleaned = "Slot_" + cleaned;
        string candidate = cleaned;
        int n = 2;
        while (usedVariables.Contains(candidate))
        {
            candidate = cleaned + n.ToString();
            n++;
        }
        usedVariables.Add(candidate);
        return candidate;
    }

    var rootNodes = GetOrAddObjectArray(asset, scs, "RootNodes");
    var allNodes = GetOrAddObjectArray(asset, scs, "AllNodes");
    var defaultChildSlot = EnsureDefaultObjectImport(asset,
        "Default__ChildSlotComponent", "ChildSlotComponent", "/Script/Astro",
        "/Script/Astro");
    var defaultScsNodeSlot = EnsureDefaultObjectImport(asset,
        "Default__SCS_Node", "SCS_Node", "/Script/Engine", "/Script/Engine");

    foreach (var nm in new[]
             {
                 "ObjectProperty", "BoolProperty", "NameProperty", "StructProperty",
                 "ArrayProperty", "GuidProperty", "VectorProperty", "RotatorProperty",
                 "Vector", "Rotator", "Guid",
                 "ChildSlotClass", "RelativeLocation", "RelativeRotation",
                 "ComponentClass", "ComponentTemplate", "ParentComponentOrVariableName",
                 "bIsParentComponentNative", "VariableGuid", "InternalVariableName",
                 "RootNodes", "AllNodes", parentName, "Root", "SceneComponent",
             })
    {
        asset.AddNameReference(new FString(nm));
    }

    int added = 0;
    var slotNames = new List<string>();
    foreach (var slotEl in slotsEl.EnumerateArray())
    {
        if (slotEl.ValueKind != System.Text.Json.JsonValueKind.Object) continue;
        string desired = slotEl.TryGetProperty("name", out var nameEl)
            && nameEl.ValueKind == System.Text.Json.JsonValueKind.String
            ? nameEl.GetString() ?? "" : $"PowerInput{added + 1}";
        string varName = NextVariableName(desired);
        var ownClass = slotEl.TryGetProperty("slot_class", out var ownClassEl)
            ? EnsureBlueprintClassImport(asset, ownClassEl.GetString()!)
            : slotClassRef;
        // Functions can only use the slot if the item has a variable for it.
        if (slotEl.TryGetProperty("variable", out var variableEl)
            && variableEl.GetBoolean())
        {
            classExport.LoadedProperties = (classExport.LoadedProperties
                    ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>())
                .Append(MakeObjectVariable(asset, varName, childSlotClass,
                    EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_InstancedReference
                    | EPropertyFlags.CPF_NonTransactional)).ToArray();
            AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
                childSlotClass);
        }
        double[] loc = ReadTriple(slotEl, "location", new[] { 0.0, 0.0, 0.0 });
        double[] rot = ReadTriple(slotEl, "rotation", new[] { 0.0, 0.0, 0.0 });

        var template = new NormalExport(asset, Array.Empty<byte>())
        {
            ObjectName = new FName(asset, varName + "_GEN_VARIABLE"),
            OuterIndex = new FPackageIndex(classIndex),
            ClassIndex = childSlotClass,
            SuperIndex = new FPackageIndex(0),
            ObjectFlags = EObjectFlags.RF_Public | EObjectFlags.RF_Transactional
                | EObjectFlags.RF_ArchetypeObject,
            Data = new List<PropertyData>
            {
                new ObjectPropertyData(new FName(asset, "ChildSlotClass")) { Value = ownClass },
                MakeVectorStruct(asset, "RelativeLocation", loc[0], loc[1], loc[2]),
                MakeRotatorStruct(asset, "RelativeRotation", rot[0], rot[1], rot[2]),
            },
        };
        // Like under the game's platforms, where the base isn't seen.
        if (slotEl.TryGetProperty("hidden", out var hiddenEl)
            && hiddenEl.GetBoolean())
            foreach (var shown in new[] { "SlotVisible", "bVisible" })
            {
                asset.AddNameReference(new FString(shown));
                asset.AddNameReference(new FString("BoolProperty"));
                template.Data.Add(new BoolPropertyData(
                    new FName(asset, shown)) { Value = false });
            }
        var needed = new List<FPackageIndex> { ownClass };
        // The items the game keeps out of this slot, like on its shredder.
        if (slotEl.TryGetProperty("refuse_list", out var refuseEl))
        {
            const string behavior = "ESlottableItemsFiltrationListBehavior";
            foreach (string text in new[] { "SlottableItemsFiltrationList",
                         "SlottableItemsFiltrationListBehavior", "EnumProperty",
                         behavior, behavior + "::Blacklist" })
                asset.AddNameReference(new FString(text));
            var refused = EnsureBlueprintClassImport(asset,
                refuseEl.GetString()!);
            needed.Add(refused);
            template.Data.Add(new ObjectPropertyData(new FName(asset,
                "SlottableItemsFiltrationList")) { Value = refused });
            template.Data.Add(new EnumPropertyData(new FName(asset,
                "SlottableItemsFiltrationListBehavior"))
            {
                EnumType = new FName(asset, behavior),
                Value = new FName(asset, behavior + "::Blacklist"),
            });
        }
        asset.Exports.Add(template);
        asset.AddNameReference(new FString(template.ObjectName.ToString()));
        int templateIndex = asset.Exports.Count;
        WireComponentExport(template, childSlotClass, defaultChildSlot,
            classIndex, needed.ToArray());

        Guid guid;
        do { guid = Guid.NewGuid(); } while (usedGuids.Contains(guid.ToString()));
        usedGuids.Add(guid.ToString());

        var node = new NormalExport(asset, Array.Empty<byte>())
        {
            ObjectName = new FName(asset, NextNodeExportName()),
            OuterIndex = new FPackageIndex(scsIndex),
            ClassIndex = scsNodeClass,
            SuperIndex = new FPackageIndex(0),
            ObjectFlags = EObjectFlags.RF_Transactional,
            Data = new List<PropertyData>
            {
                new ObjectPropertyData(new FName(asset, "ComponentClass")) { Value = childSlotClass },
                new ObjectPropertyData(new FName(asset, "ComponentTemplate"))
                {
                    Value = new FPackageIndex(templateIndex),
                },
                new NamePropertyData(new FName(asset, "ParentComponentOrVariableName"))
                {
                    Value = new FName(asset, parentName),
                },
                new BoolPropertyData(new FName(asset, "bIsParentComponentNative"))
                {
                    Value = parentNative,
                },
                MakeGuidStruct(asset, "VariableGuid", guid),
                new NamePropertyData(new FName(asset, "InternalVariableName"))
                {
                    Value = new FName(asset, varName),
                },
            },
        };
        asset.Exports.Add(node);
        asset.AddNameReference(new FString(node.ObjectName.ToString()));
        asset.AddNameReference(new FString(varName));
        int nodeIndex = asset.Exports.Count;
        WireScsNodeExport(node, new FPackageIndex(templateIndex), childSlotClass,
            scsNodeClass, defaultScsNodeSlot, scsIndex);
        WireDefaults(asset, nodeIndex, templateIndex);
        AddPreloadDep(scs.CreateBeforeSerializationDependencies,
            new FPackageIndex(nodeIndex));

        rootNodes.Value = rootNodes.Value
            .Append(new ObjectPropertyData(new FName(asset, "None"))
            {
                Value = new FPackageIndex(nodeIndex),
            })
            .ToArray();
        allNodes.Value = allNodes.Value
            .Append(new ObjectPropertyData(new FName(asset, "None"))
            {
                Value = new FPackageIndex(nodeIndex),
            })
            .ToArray();
        slotNames.Add(varName);
        added++;
    }

    if (added == 0)
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path, added = 0, slots = slotNames,
        }));
        return 0;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, added, slots = slotNames, exports = asset.Exports.Count,
    }));
    return 0;
}

if (command == "bp-pointers")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade bp-pointers <file.uasset> <FunctionName>");
        return 2;
    }
    var function = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == args[2]);
    if (function == null)
    {
        Console.Error.WriteLine("No such function: " + args[2]);
        return 4;
    }
    var seen = new HashSet<object>(ReferenceEqualityComparer.Instance);
    void Walk(object? obj, int depth)
    {
        if (obj == null || depth > 12 || !seen.Add(obj)) return;
        if (obj is KismetPropertyPointer pointer)
        {
            string path = pointer.New?.Path == null ? ""
                : string.Join("/", pointer.New.Path.Select(f => f.ToString()));
            Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
            {
                old = pointer.Old?.Index,
                path,
                owner = pointer.New?.ResolvedOwner?.Index,
            }));
            return;
        }
        if (obj is System.Collections.IEnumerable list && obj is not string)
        {
            foreach (var child in list) Walk(child, depth + 1);
            return;
        }
        var type = obj.GetType();
        if (!typeof(KismetExpression).IsAssignableFrom(type)
            && obj is not KismetPropertyPointer) return;
        foreach (var field in type.GetFields(
            System.Reflection.BindingFlags.Public
            | System.Reflection.BindingFlags.Instance))
        {
            if (field.FieldType == typeof(object)
                || field.Name is "Tag" or "RawValue") continue;
            Walk(field.GetValue(obj), depth + 1);
        }
    }
    foreach (var expression in function.ScriptBytecode)
        Walk(expression, 0);
    return 0;
}

if (command == "bp-add-components")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade bp-add-components <file.uasset> <components.json>");
        return 2;
    }
    System.Text.Json.JsonDocument doc;
    try
    {
        doc = System.Text.Json.JsonDocument.Parse(File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read components: {ex.Message}");
        return 2;
    }
    var settings = doc.RootElement;
    if (settings.ValueKind != System.Text.Json.JsonValueKind.Object
        || !settings.TryGetProperty("components", out var componentsEl)
        || componentsEl.ValueKind != System.Text.Json.JsonValueKind.Array)
    {
        Console.Error.WriteLine(
            "Components JSON must be an object with a 'components' array.");
        return 2;
    }
    ClassExport? classExport = asset.Exports.OfType<ClassExport>()
        .FirstOrDefault(e => e.ObjectName.ToString().EndsWith("_C"));
    if (classExport == null)
    {
        Console.Error.WriteLine("No Blueprint class export found.");
        return 4;
    }
    int classIndex = asset.Exports.IndexOf(classExport) + 1;
    var scs = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
            e.ObjectName.ToString().StartsWith("SimpleConstructionScript",
                StringComparison.Ordinal)
            && e.OuterIndex.Index == classIndex)
        ?? asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
            e.ObjectName.ToString().StartsWith("SimpleConstructionScript",
                StringComparison.Ordinal));
    if (scs == null)
    {
        Console.Error.WriteLine("No SimpleConstructionScript export found.");
        return 4;
    }
    int scsIndex = asset.Exports.IndexOf(scs) + 1;
    scs.Data ??= new List<PropertyData>();
    var scsNodeClass = EnsureAssetImport(asset, "/Script/Engine/SCS_Node",
        "Class", "/Script/CoreUObject");
    ArrayPropertyData? rootNodes = null;
    ArrayPropertyData? allNodes = null;
    var usedVariables = new HashSet<string>(StringComparer.Ordinal);
    var usedExports = new HashSet<string>(
        asset.Exports.Select(e => e.ObjectName.ToString()), StringComparer.Ordinal);
    var usedGuids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    foreach (var e in asset.Exports.OfType<NormalExport>())
    {
        if (e.Data == null) continue;
        foreach (var p in e.Data)
        {
            if (p is NamePropertyData np && p.Name.ToString() == "InternalVariableName")
                usedVariables.Add(np.Value.ToString());
            else if (p is StructPropertyData sp && p.Name.ToString() == "VariableGuid")
            {
                var g = sp.Value.OfType<GuidPropertyData>().FirstOrDefault();
                if (g != null) usedGuids.Add(g.Value.ToString());
            }
        }
    }
    var addedNames = new List<string>();
    int added = 0;
    foreach (var componentEl in componentsEl.EnumerateArray())
    {
        if (componentEl.ValueKind != System.Text.Json.JsonValueKind.Object)
            continue;
        string className = componentEl.TryGetProperty("class", out var classEl)
            ? classEl.GetString() ?? "" : "";
        if (className.Length == 0) continue;
        string desired = componentEl.TryGetProperty("name", out var nameEl)
            ? nameEl.GetString() ?? "" : "";
        string componentParent = "Root";
        if (componentEl.TryGetProperty("parent", out var componentParentEl)
            && componentParentEl.ValueKind == System.Text.Json.JsonValueKind.String)
            componentParent = componentParentEl.GetString() ?? "";
        bool componentParentNative = true;
        if (componentEl.TryGetProperty("native", out var componentNativeEl)
            && (componentNativeEl.ValueKind == System.Text.Json.JsonValueKind.True
                || componentNativeEl.ValueKind == System.Text.Json.JsonValueKind.False))
            componentParentNative = componentNativeEl.GetBoolean();
        // A part that sits inside another added part, like a small spot
        // inside a bigger one.
        NormalExport? holder = null;
        if (componentEl.TryGetProperty("inside", out var insideEl)
            && insideEl.ValueKind == System.Text.Json.JsonValueKind.String)
        {
            string inside = insideEl.GetString() ?? "";
            holder = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
                e.Data != null && e.Data.OfType<NamePropertyData>().Any(p =>
                    p.Name.ToString() == "InternalVariableName"
                    && p.Value.ToString() == inside));
            if (holder == null)
            {
                Console.Error.WriteLine($"No part named {inside}.");
                return 4;
            }
            componentParent = "";
        }
        if (componentParent.Length > 0)
            asset.AddNameReference(new FString(componentParent));
        string baseName = System.Text.RegularExpressions.Regex.Replace(
            desired, "[^A-Za-z0-9_]", "_").Trim('_');
        if (baseName.Length == 0 || char.IsDigit(baseName[0]))
            baseName = "Component" + (added + 1);
        bool alreadyPresent = asset.Exports.OfType<NormalExport>().Any(e =>
            e.Data != null && e.Data.OfType<NamePropertyData>().Any(p =>
                p.Name.ToString() == "InternalVariableName"
                && p.Value.ToString() == baseName));
        if (alreadyPresent)
        {
            addedNames.Add(baseName);
            continue;
        }
        string varName = baseName;
        string candidate = varName;
        int suffix = 2;
        while (usedVariables.Contains(candidate))
        {
            candidate = varName + suffix.ToString();
            suffix++;
        }
        varName = candidate;
        usedVariables.Add(varName);
        var componentClass = EnsureAssetImport(asset, className, "Class",
            "/Script/CoreUObject");
        string[] classBits = className.Trim('/').Split('/');
        string simpleClassName = classBits[^1];
        string classPackagePath = classBits.Length > 1
            ? "/" + string.Join('/', classBits[..^1]) : "/Script/CoreUObject";
        var defaultObject = EnsureDefaultObjectImport(asset,
            "Default__" + simpleClassName, simpleClassName, classPackagePath,
            classPackagePath);
        var defaultScsNode = EnsureDefaultObjectImport(asset,
            "Default__SCS_Node", "SCS_Node", "/Script/Engine", "/Script/Engine");

        var templateData = new List<PropertyData>();
        var needed = new List<FPackageIndex>();
        if (componentEl.TryGetProperty("props", out var propsEl)
            && propsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var propEl in propsEl.EnumerateArray())
            {
                var prop = MakeComponentProp(asset, propEl, needed);
                if (prop != null) templateData.Add(prop);
            }
        }
        var template = new NormalExport(asset, Array.Empty<byte>())
        {
            ObjectName = new FName(asset, varName + "_GEN_VARIABLE"),
            OuterIndex = new FPackageIndex(classIndex),
            ClassIndex = componentClass,
            SuperIndex = new FPackageIndex(0),
            ObjectFlags = EObjectFlags.RF_Public | EObjectFlags.RF_Transactional
                | EObjectFlags.RF_ArchetypeObject,
            Data = templateData,
        };
        // Without these the game reads past the end and stops while loading.
        if (simpleClassName == "StaticMeshComponent")
            template.Extras = new byte[ModelTailSize];
        asset.Exports.Add(template);
        asset.AddNameReference(new FString(template.ObjectName.ToString()));
        int templateIndex = asset.Exports.Count;
        WireComponentExport(template, componentClass, defaultObject,
            classIndex, needed.ToArray());
        if (componentEl.TryGetProperty("variable", out _))
        {
            // Lets the item's own logic reach this part by its name.
            classExport.LoadedProperties = (classExport.LoadedProperties
                    ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>())
                .Append(MakeObjectVariable(asset, varName, componentClass,
                    EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_InstancedReference
                    | EPropertyFlags.CPF_NonTransactional)).ToArray();
            AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
                componentClass);
        }

        Guid guid;
        do { guid = Guid.NewGuid(); } while (usedGuids.Contains(guid.ToString()));
        usedGuids.Add(guid.ToString());

        string nodeName = "SCS_Node_" + added;
        int bump = 0;
        while (usedExports.Contains(nodeName))
        {
            bump++;
            nodeName = "SCS_Node_" + bump;
        }
        usedExports.Add(nodeName);
        var node = new NormalExport(asset, Array.Empty<byte>())
        {
            ObjectName = new FName(asset, nodeName),
            OuterIndex = new FPackageIndex(scsIndex),
            ClassIndex = scsNodeClass,
            SuperIndex = new FPackageIndex(0),
            ObjectFlags = EObjectFlags.RF_Transactional,
            Data = new List<PropertyData>
            {
                new ObjectPropertyData(new FName(asset, "ComponentClass"))
                {
                    Value = componentClass,
                },
                new ObjectPropertyData(new FName(asset, "ComponentTemplate"))
                {
                    Value = new FPackageIndex(templateIndex),
                },
            },
        };
        if (componentParent.Length > 0)
        {
            node.Data.Add(new NamePropertyData(new FName(asset, "ParentComponentOrVariableName"))
            {
                Value = new FName(asset, componentParent),
            });
            node.Data.Add(new BoolPropertyData(new FName(asset, "bIsParentComponentNative"))
            {
                Value = componentParentNative,
            });
        }
        node.Data.Add(MakeGuidStruct(asset, "VariableGuid", guid));
        node.Data.Add(new NamePropertyData(new FName(asset, "InternalVariableName"))
        {
            Value = new FName(asset, varName),
        });
        asset.Exports.Add(node);
        asset.AddNameReference(new FString(nodeName));
        asset.AddNameReference(new FString(varName));
        int nodeIndex = asset.Exports.Count;
        WireScsNodeExport(node, new FPackageIndex(templateIndex), componentClass,
            scsNodeClass, defaultScsNode, scsIndex);
        WireDefaults(asset, nodeIndex, templateIndex);
        AddPreloadDep(scs.CreateBeforeSerializationDependencies,
            new FPackageIndex(nodeIndex));
        rootNodes ??= GetOrAddObjectArray(asset, scs, "RootNodes");
        allNodes ??= GetOrAddObjectArray(asset, scs, "AllNodes");
        var siblings = rootNodes;
        if (holder != null)
        {
            siblings = GetOrAddObjectArray(asset, holder, "ChildNodes");
            AddPreloadDep(holder.CreateBeforeSerializationDependencies,
                new FPackageIndex(nodeIndex));
        }
        siblings.Value = siblings.Value
            .Append(new ObjectPropertyData(new FName(asset, "None"))
            {
                Value = new FPackageIndex(nodeIndex),
            })
            .ToArray();
        allNodes.Value = allNodes.Value
            .Append(new ObjectPropertyData(new FName(asset, "None"))
            {
                Value = new FPackageIndex(nodeIndex),
            })
            .ToArray();
        addedNames.Add(varName);
        added++;
    }
    foreach (var nm in new[]
             {
                 "ObjectProperty", "BoolProperty", "IntProperty", "FloatProperty",
                 "NameProperty", "StructProperty", "ArrayProperty", "GuidProperty",
                 "ComponentClass", "ComponentTemplate",
                 "ParentComponentOrVariableName", "bIsParentComponentNative",
                 "VariableGuid", "InternalVariableName", "RootNodes", "AllNodes",
                 "Root", "SceneComponent",
             })
    {
        asset.AddNameReference(new FString(nm));
    }
    if (added == 0)
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path, added = 0, components = addedNames,
        }));
        return 0;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, added, components = addedNames,
        exports = asset.Exports.Count,
    }));
    return 0;
}

if (command == "bp-add-function")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade bp-add-function <file.uasset> "
            + "<FunctionName> [empty|gt-destroy|<body.json>]");
        return 2;
    }
    string fnName = args[2];
    string bodySpec = args.Length >= 4 ? args[3] : "empty";
    string? bodyJson = null;
    if (bodySpec.EndsWith(".json", StringComparison.OrdinalIgnoreCase))
    {
        if (!File.Exists(bodySpec))
        {
            Console.Error.WriteLine("Body JSON not found: " + bodySpec);
            return 4;
        }
        bodyJson = File.ReadAllText(bodySpec);
    }

    // Reuse a previous build of the same function instead of duplicating it.
    var existingFunction = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(existing => existing.ObjectName.ToString() == fnName);
    var classExport = asset.Exports.OfType<ClassExport>()
        .FirstOrDefault(e => e.ObjectName.ToString().EndsWith("_C"));
    if (classExport == null)
    {
        Console.Error.WriteLine("No Blueprint class export found.");
        return 4;
    }
    int classIndex = asset.Exports.IndexOf(classExport) + 1;
    // Cooked game blueprints may not have these names yet, and a name added
    // while saving is too late.
    foreach (var knownName in new[]
             {
                 "ArrayProperty", "StructProperty", "NameProperty",
                 "EnumProperty", "BoolProperty", "FloatProperty",
                 "TextProperty", "ObjectProperty", "ByteProperty",
                 "IntProperty",
             })
        asset.AddNameReference(new FString(knownName));
    // Kismet property pointers use the FFieldPath form only when the package
    // advertises a recent FReleaseObjectVersion. Kit-built packages can be
    // older than the extracted game assets, so raise it before emitting.
    var releaseGuid = CustomVersion.GetCustomVersionGuidFromFriendlyName(
        "FReleaseObjectVersion");
    int requiredRelease = (int)UAssetAPI.CustomVersions
        .FReleaseObjectVersion.FFieldPathOwnerSerialization;
    var releaseEntry = asset.CustomVersionContainer
        .FirstOrDefault(v => v.Key == releaseGuid);
    if (releaseEntry == null)
        asset.CustomVersionContainer.Add(
            new CustomVersion(releaseGuid, requiredRelease));
    else if (releaseEntry.Version < requiredRelease)
        releaseEntry.Version = requiredRelease;
    var functionClass = EnsureAssetImport(asset, "/Script/CoreUObject/Function",
        "Class", "/Script/CoreUObject");

    int EnsureFunctionImport(string classPath, string className, string funcName)
    {
        var classRef = EnsureAssetImport(asset, classPath + "/" + className,
            "Class", "/Script/CoreUObject");
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ObjectName.ToString() == funcName
                && imp.ClassName?.ToString() == "Function"
                && imp.OuterIndex.Index == classRef.Index)
                return -i - 1;
        }
        return asset.AddImport(new Import("/Script/CoreUObject", "Function",
            classRef, funcName, false, asset)).Index;
    }

    static int SizeOf(UAsset a, UAssetAPI.Kismet.Bytecode.KismetExpression e)
    {
        using var ms = new MemoryStream();
        using var writer = new AssetBinaryWriter(ms, a);
        // Write leaves out the byte that says which instruction it is.
        return e.Write(writer) + 1;
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression IntConst(int value)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_IntConst { Value = value };

    UAssetAPI.Kismet.Bytecode.KismetExpression FloatConst(float value)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_FloatConst { Value = value };

    UAssetAPI.Kismet.Bytecode.KismetExpression StringConst(string value)
        => value.All(char.IsAscii)
            ? new UAssetAPI.Kismet.Bytecode.Expressions.EX_StringConst
                { Value = value }
            : new UAssetAPI.Kismet.Bytecode.Expressions.EX_UnicodeStringConst
                { Value = value };

    UAssetAPI.Kismet.Bytecode.KismetExpression TextConst(string value)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_TextConst
        {
            Value = new UAssetAPI.Kismet.Bytecode.FScriptText
            {
                TextLiteralType = UAssetAPI.Kismet.Bytecode
                    .EBlueprintTextLiteralType.InvariantText,
                InvariantLiteralString = StringConst(value),
            },
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression NameConst(string value)
    {
        asset.AddNameReference(new FString(value));
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_NameConst
        {
            Value = new FName(asset, value),
        };
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression MathCall(string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMath
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                "/Script/Engine", "KismetMathLibrary", func)),
            Parameters = parameters,
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression StringCall(string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMath
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                "/Script/Engine", "KismetStringLibrary", func)),
            Parameters = parameters,
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression PureCall(string classPath,
        string className, string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMath
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                classPath, className, func)),
            Parameters = parameters,
        };

    // A pure function from the engine's array library (Length, Get).
    UAssetAPI.Kismet.Bytecode.KismetExpression ArrayCall(string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
    {
        int function = EnsureFunctionImport("/Script/Engine",
            "KismetArrayLibrary", func);
        var call = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
        {
            StackNode = new FPackageIndex(function),
            Parameters = parameters,
        };
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_ObjectConst
                {
                    Value = EnsureDefaultObjectImport(asset,
                        "Default__KismetArrayLibrary", "KismetArrayLibrary",
                        "/Script/Engine", "/Script/Engine"),
                },
            Offset = (uint)SizeOf(asset, call),
            RValuePointer = Pointer(function, "ReturnValue"),
            ContextExpression = call,
        };
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression DeltaSeconds()
        => PureCall("/Script/Engine", "GameplayStatics",
            "GetWorldDeltaSeconds",
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self());

    // The item's own power part, reached by name like the game's machines do.
    UAssetAPI.Kismet.Bytecode.KismetExpression PowerComponent()
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, "Power"),
        };

    KismetPropertyPointer PowerProperty(string name)
    {
        int owner = EnsureAssetImport(asset, "/Script/Astro/PowerComponent",
            "Class", "/Script/CoreUObject").Index;
        asset.AddNameReference(new FString(name));
        var path = new FFieldPath(
            new[] { new FName(asset, name) }, new FPackageIndex(owner),
            asset.Exports.Count);
        return new KismetPropertyPointer(path);
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression PowerPropertyRead(string name)
    {
        var pointer = PowerProperty(name);
        var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = pointer,
        };
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = PowerComponent(),
            Offset = (uint)SizeOf(asset, read),
            RValuePointer = pointer,
            ContextExpression = read,
        };
    }

    KismetPropertyPointer Pointer(int owner, string name)
    {
        asset.AddNameReference(new FString(name));
        return new KismetPropertyPointer(new FFieldPath(
            new[] { new FName(asset, name) }, new FPackageIndex(owner),
            // The function being made isn't in the file yet.
            asset.Exports.Count + 1));
    }

    // target->function(parameters), for a function that returns a value.
    UAssetAPI.Kismet.Bytecode.KismetExpression CallOn(
        UAssetAPI.Kismet.Bytecode.KismetExpression target, string classPath,
        string className, string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
    {
        int function = EnsureFunctionImport(classPath, className, func);
        var call = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
        {
            StackNode = new FPackageIndex(function),
            Parameters = parameters,
        };
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = target,
            Offset = (uint)SizeOf(asset, call),
            RValuePointer = Pointer(function, "ReturnValue"),
            ContextExpression = call,
        };
    }

    // The power an item gives or takes is not saved by the game, so it is kept
    // in a number of the item's own.
    UAssetAPI.Kismet.Bytecode.KismetExpression PowerNumber(string name,
                                                           bool saved)
    {
        asset.AddNameReference(new FString(name));
        asset.AddNameReference(new FString("FloatProperty"));
        var known = classExport.LoadedProperties
            ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>();
        if (known.All(p => p.Name.ToString() != name))
            classExport.LoadedProperties = known.Append(
                new UAssetAPI.FieldTypes.FGenericProperty
                {
                    SerializedType = new FName(asset, "FloatProperty"),
                    Name = new FName(asset, name),
                    Flags = EObjectFlags.RF_Public
                        | EObjectFlags.RF_LoadCompleted,
                    ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                    ElementSize = 4,
                    PropertyFlags = EPropertyFlags.CPF_Edit
                        | EPropertyFlags.CPF_BlueprintVisible
                        | EPropertyFlags.CPF_DisableEditOnInstance
                        | (saved ? EPropertyFlags.CPF_SaveGame
                            : EPropertyFlags.CPF_Transient),
                    RepNotifyFunc = new FName(asset, "None"),
                    BlueprintReplicationCondition =
                        UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                }).ToArray();
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, name),
        };
    }

    // A true/false variable on the item itself, saved with the game. It starts
    // out false.
    var switchesOn = new HashSet<string>();
    var switchesUnsaved = new HashSet<string>();
    UAssetAPI.Kismet.Bytecode.KismetExpression Switch(string name)
    {
        asset.AddNameReference(new FString(name));
        asset.AddNameReference(new FString("BoolProperty"));
        var known = classExport.LoadedProperties
            ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>();
        if (known.All(p => p.Name.ToString() != name))
            classExport.LoadedProperties = known.Append(
                new UAssetAPI.FieldTypes.FBoolProperty
                {
                    SerializedType = new FName(asset, "BoolProperty"),
                    Name = new FName(asset, name),
                    Flags = EObjectFlags.RF_Public
                        | EObjectFlags.RF_LoadCompleted,
                    ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                    ElementSize = 1,
                    // Which prompt is up starts over when a game is loaded.
                    PropertyFlags = EPropertyFlags.CPF_Edit
                        | EPropertyFlags.CPF_BlueprintVisible
                        | EPropertyFlags.CPF_DisableEditOnInstance
                        | (switchesUnsaved.Contains(name)
                            || name.StartsWith("AOYShown", StringComparison.Ordinal)
                            ? EPropertyFlags.CPF_Transient
                            : EPropertyFlags.CPF_SaveGame),
                    RepNotifyFunc = new FName(asset, "None"),
                    BlueprintReplicationCondition =
                        UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                    FieldSize = 1,
                    ByteMask = 1,
                    FieldMask = 255,
                    NativeBool = true,
                    Value = true,
                }).ToArray();
        // The item's defaults say which Toggles start on.
        var defaults = asset.Exports.OfType<NormalExport>()
            .First(e => e.ObjectName.ToString().StartsWith("Default__",
                StringComparison.Ordinal));
        defaults.Data.RemoveAll(p => p.Name.ToString() == name);
        if (switchesOn.Contains(name))
            defaults.Data.Add(new BoolPropertyData(new FName(asset, name))
            {
                Value = true,
            });
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, name),
        };
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression LocalPlayer()
        => PureCall("/Script/Astro", "AstroPlayStatics",
            "GetLocalPlayController",
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self());

    var body = new List<UAssetAPI.Kismet.Bytecode.KismetExpression>();

    var jumps = new List<(UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot node,
                         int target)>();

    // Network power totals (generated / consumed / stored) are sums over the
    // item's power network, computed once per function when first read.
    bool netPowerReady = false;
    var netLabels = new List<int>();
    var netPatches = new List<(UAssetAPI.Kismet.Bytecode.KismetExpression jump,
                               int label)>();

    void PowerCall(string function, UAssetAPI.Kismet.Bytecode.KismetExpression value)
    {
        var call = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                "/Script/Astro", "PowerComponent", function)),
            Parameters = new[] { value },
        };
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = PowerComponent(),
            Offset = (uint)SizeOf(asset, call),
            RValuePointer = new KismetPropertyPointer(new FFieldPath(
                Array.Empty<FName>(), new FPackageIndex(0),
                asset.Exports.Count)),
            ContextExpression = call,
        });
    }

    // Hands the amount the IOs asked for to the power part, when it is a new
    // one. The game only notices a change when the part is switched off and on.
    void ApplyPower(bool both, bool keep)
    {
        UAssetAPI.Kismet.Bytecode.KismetExpression Wanted()
            => PowerNumber("AOYPower", keep);
        UAssetAPI.Kismet.Bytecode.KismetExpression Compare(string how)
            => MathCall(how, Wanted(), FloatConst(0f));
        var jump = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
        {
            BooleanExpression = MathCall("BooleanOR",
                MathCall("Not_PreBool", Switch("AOYShownPower")),
                MathCall("NotEqual_FloatFloat", Wanted(),
                    PowerNumber("AOYPowerNow", false))),
        };
        body.Add(jump);
        PowerCall("SetEnabled",
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_False());
        if (both)
            foreach (var (name, how) in new[] {
                ("bIsGenerator", "Greater_FloatFloat"),
                ("bIsLoad", "Less_FloatFloat") })
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                {
                    VariableExpression = PowerPropertyRead(name),
                    AssignmentExpression = Compare(how),
                });
        PowerCall("SetNetPowerOutput", Wanted());
        PowerCall("SetEnabled", Compare("NotEqual_FloatFloat"));
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, "AOYPowerNow"),
            Variable = PowerNumber("AOYPowerNow", false),
            Expression = Wanted(),
        });
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
        {
            VariableExpression = Switch("AOYShownPower"),
            AssignmentExpression =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_True(),
        });
        jumps.Add((jump, body.Count));
    }

    string ExprType(System.Text.Json.JsonElement expr)
        => expr.TryGetProperty("type", out var typeEl)
            ? typeEl.GetString() ?? "number" : "number";

    UAssetAPI.Kismet.Bytecode.KismetExpression BuildExpr(
        System.Text.Json.JsonElement expr)
    {
        if (expr.TryGetProperty("const", out var constant))
        {
            string ctype = ExprType(expr);
            if (ctype == "bool")
                return constant.GetBoolean()
                    ? new UAssetAPI.Kismet.Bytecode.Expressions.EX_True()
                    : new UAssetAPI.Kismet.Bytecode.Expressions.EX_False();
            if (ctype == "str") return StringConst(constant.GetString() ?? "");
            // Every number is one decimal "number" kind.
            return FloatConst((float)constant.GetDouble());
        }
        if (expr.TryGetProperty("math", out var mathOp))
        {
            string op = mathOp.GetString() ?? "add";
            var a = BuildExpr(expr.GetProperty("a"));
            var b = BuildExpr(expr.GetProperty("b"));
            string name = op switch
            {
                "add" => "Add_FloatFloat",
                "subtract" => "Subtract_FloatFloat",
                "multiply" => "Multiply_FloatFloat",
                "divide" => "Divide_FloatFloat",
                _ => throw new InvalidOperationException("Unknown math: " + op),
            };
            return MathCall(name, a, b);
        }
        if (expr.TryGetProperty("bool", out var boolOp))
        {
            string op = boolOp.GetString() ?? "and";
            if (op == "not")
                return MathCall("Not_PreBool", BuildExpr(expr.GetProperty("a")));
            string name = op switch
            {
                "and" => "BooleanAND",
                "or" => "BooleanOR",
                "xor" => "BooleanXOR",
                _ => throw new InvalidOperationException(
                    "Unknown boolean: " + op),
            };
            return MathCall(name, BuildExpr(expr.GetProperty("a")),
                BuildExpr(expr.GetProperty("b")));
        }
        if (expr.TryGetProperty("dt", out _))
            return DeltaSeconds();
        // The value itself while the condition is true, otherwise an empty one.
        if (expr.TryGetProperty("only_if", out var onlyIf))
        {
            var passed = BuildExpr(expr.GetProperty("a"));
            var condition = BuildExpr(onlyIf);
            // With several Ifs on one pin, the next one gets its turn.
            var next = expr.TryGetProperty("else", out var elseEl)
                ? BuildExpr(elseEl) : null;
            return ExprType(expr) switch
            {
                "bool" when next != null => MathCall("BooleanOR",
                    MathCall("BooleanAND", condition, passed),
                    MathCall("BooleanAND", next,
                        MathCall("Not_PreBool", BuildExpr(onlyIf)))),
                "bool" => MathCall("BooleanAND", condition, passed),
                "str" => MathCall("SelectString", passed,
                    next ?? StringConst(""),
                    condition),
                _ => MathCall("SelectFloat", passed,
                    next ?? FloatConst(0f),
                    condition),
            };
        }
        if (expr.TryGetProperty("toggled", out var toggled))
            return Switch(toggled.GetString()!);
        if (expr.TryGetProperty("var", out var varName))
        {
            string name = varName.GetString()!;
            return ExprType(expr) == "bool"
                ? Switch(name) : PowerNumber(name, true);
        }
        if (expr.TryGetProperty("local_player", out _))
            return PureCall("/Script/Engine", "KismetSystemLibrary", "IsValid",
                LocalPlayer());
        if (expr.TryGetProperty("looked_at", out _))
        {
            int item = EnsureAssetImport(asset, "/Script/Astro/PhysicalItem",
                "Class", "/Script/CoreUObject").Index;
            return CallOn(
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                {
                    Variable = Pointer(item, "TooltipComponent"),
                },
                "/Script/Astro", "TooltipComponent", "GetHasFocus");
        }
        if (expr.TryGetProperty("key_pressed", out var pressed))
        {
            string keyName = pressed.GetString() ?? "";
            asset.AddNameReference(new FString(keyName));
            return CallOn(LocalPlayer(), "/Script/Engine", "PlayerController",
                "WasInputKeyJustPressed",
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_StructConst
                {
                    Struct = EnsureAssetImport(asset, "/Script/InputCore/Key",
                        "ScriptStruct", "/Script/CoreUObject"),
                    StructSize = 32,
                    Value = new UAssetAPI.Kismet.Bytecode.KismetExpression[]
                    {
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_NameConst
                        {
                            Value = new FName(asset, keyName),
                        },
                    },
                });
        }
        if (expr.TryGetProperty("io_input", out _))
            return PowerPropertyRead("CurrentAvailablePower");
        if (expr.TryGetProperty("power_total", out var powerTotal))
        {
            EnsureNetPower();
            string which = powerTotal.GetString() ?? "generated";
            return FloatMember(which switch
            {
                "consumed" => "AOYNetConsumed",
                "stored" => "AOYNetStored",
                _ => "AOYNetGenerated",
            });
        }
        if (expr.TryGetProperty("cmp", out var cmp))
        {
            string op = cmp.GetString() ?? "gt";
            string operand = expr.TryGetProperty("operand", out var operandEl)
                ? operandEl.GetString() ?? "int" : "int";
            var a = BuildExpr(expr.GetProperty("a"));
            var b = BuildExpr(expr.GetProperty("b"));
            if (operand == "str")
            {
                string stringName = op switch
                {
                    "eq" => "EqualEqual_StrStr",
                    "neq" => "NotEqual_StrStr",
                    _ => throw new InvalidOperationException(
                        "Unknown string comparison: " + op),
                };
                return StringCall(stringName, a, b);
            }
            if (operand == "item")
            {
                string classCmp = op switch
                {
                    "eq" => "EqualEqual_ClassClass",
                    "neq" => "NotEqual_ClassClass",
                    _ => throw new InvalidOperationException(
                        "Unknown item comparison: " + op),
                };
                return MathCall(classCmp, a, b);
            }
            if (operand == "bool")
            {
                var different = MathCall("BooleanXOR", a, b);
                return op switch
                {
                    "neq" => different,
                    "eq" => MathCall("Not_PreBool", different),
                    _ => throw new InvalidOperationException(
                        "Unknown boolean comparison: " + op),
                };
            }
            string name = op switch
            {
                "gt" => "Greater_FloatFloat",
                "lt" => "Less_FloatFloat",
                "gte" => "GreaterEqual_FloatFloat",
                "lte" => "LessEqual_FloatFloat",
                "eq" => "EqualEqual_FloatFloat",
                "neq" => "NotEqual_FloatFloat",
                _ => throw new InvalidOperationException("Unknown cmp: " + op),
            };
            return MathCall(name, a, b);
        }
        if (expr.TryGetProperty("storage_list", out var listIo))
        {
            string ioId = listIo.GetString() ?? "";
            LoadSlot(ioId);
            return SlotCall("GetSlotItems", SlotMember(ioId));
        }
        if (expr.TryGetProperty("list_count", out var listCount))
            return MathCall("Conv_IntToFloat",
                ArrayCall("Array_Length", BuildExpr(listCount)));
        if (expr.TryGetProperty("list_item", out var listItem))
        {
            // The game's own item blueprints read slot lists with the array
            // library's Array_Get (it works on a call result, unlike the
            // ArrayGetByRef opcode which expects a plain array variable).
            var read = ArrayCall("Array_Get", BuildExpr(listItem),
                MathCall("FFloor", BuildExpr(expr.GetProperty("at"))));
            return CallOn(read, "/Script/Astro", "PhysicalItem",
                "GetFunctionalItemTypeClass");
        }
        if (expr.TryGetProperty("item", out var itemRef))
        {
            var classImport = EnsureBlueprintClassImport(asset,
                itemRef.GetString() ?? "");
            return new UAssetAPI.Kismet.Bytecode.Expressions.EX_ObjectConst
            {
                Value = classImport,
            };
        }
        throw new InvalidOperationException("Unsupported expression");
    }

    var ioSlotNames = new Dictionary<string, string>();
    if (bodyJson != null)
    {
        using var slotDoc = System.Text.Json.JsonDocument.Parse(bodyJson);
        if (slotDoc.RootElement.TryGetProperty("io_slots", out var slotMap)
            && slotMap.ValueKind == System.Text.Json.JsonValueKind.Object)
            foreach (var pair in slotMap.EnumerateObject())
                ioSlotNames[pair.Name] = pair.Value.GetString() ?? "";
    }

    // One hidden slot-reference member per storage IO, so an expression can
    // read two different slots without one overwriting the other.
    string SlotMemberName(string ioId)
    {
        var bits = new System.Text.StringBuilder("AOYSlot");
        foreach (char c in ioId)
            bits.Append(char.IsAsciiLetterOrDigit(c) ? c : '_');
        return bits.ToString();
    }

    void EnsureSlotMember(string member)
    {
        asset.AddNameReference(new FString(member));
        asset.AddNameReference(new FString("StructProperty"));
        var known = classExport.LoadedProperties
            ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>();
        if (known.Any(p => p.Name.ToString() == member))
            return;
        var slotType = EnsureAssetImport(asset,
            "/Script/Astro/SlotReference", "ScriptStruct",
            "/Script/CoreUObject");
        AddPreloadDep(classExport.SerializationBeforeSerializationDependencies,
            slotType);
        classExport.LoadedProperties = known.Append(
            new UAssetAPI.FieldTypes.FStructProperty
            {
                SerializedType = new FName(asset, "StructProperty"),
                Name = new FName(asset, member),
                Flags = EObjectFlags.RF_Public | EObjectFlags.RF_LoadCompleted,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 16,
                PropertyFlags = EPropertyFlags.CPF_Edit
                    | EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_DisableEditOnInstance
                    | EPropertyFlags.CPF_Transient,
                RepNotifyFunc = new FName(asset, "None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                Struct = slotType,
            }).ToArray();
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression SlotMember(string ioId)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, SlotMemberName(ioId)),
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression SlotCall(string function,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
        => PureCall("/Script/Astro", "SlotsComponent", function, parameters);

    void LoadSlot(string ioId)
    {
        string member = SlotMemberName(ioId);
        EnsureSlotMember(member);
        string slotVar = ioSlotNames.TryGetValue(ioId, out var mapped)
            && mapped.Length > 0 ? mapped : "IO" + ioId;
        var component = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, slotVar),
        };
        var reference = CallOn(component, "/Script/Astro",
            "ChildSlotComponent", "MakeReference");
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, member),
            Variable = SlotMember(ioId),
            Expression = reference,
        });
    }

    // Hands the item's cable plugs to its InterruptPowerConnection part, in
    // the same steps as the game's Power Switch does.
    void CutPower(string part, string[] plugs)
    {
        const string list = "AOYCutPlugs";
        var held = new List<UAssetAPI.Kismet.Bytecode.KismetExpression>();
        for (int i = 0; i < plugs.Length; i++)
        {
            string member = "AOYCutPlug" + (char)('A' + i / 26)
                + (char)('A' + i % 26);
            EnsureSlotMember(member);
            var read = new UAssetAPI.Kismet.Bytecode.Expressions
                .EX_InstanceVariable { Variable = Pointer(classIndex, member) };
            body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
            {
                Value = Pointer(classIndex, member),
                Variable = read,
                Expression = CallOn(
                    new UAssetAPI.Kismet.Bytecode.Expressions
                        .EX_InstanceVariable
                    {
                        Variable = Pointer(classIndex, plugs[i]),
                    }, "/Script/Astro", "ChildSlotComponent", "MakeReference"),
            });
            held.Add(read);
        }
        asset.AddNameReference(new FString(list));
        if (classExport.LoadedProperties.All(p => p.Name.ToString() != list))
        {
            var one = (UAssetAPI.FieldTypes.FStructProperty)classExport
                .LoadedProperties.First(
                    p => p.Name.ToString() == "AOYCutPlugAA");
            classExport.LoadedProperties = classExport.LoadedProperties.Append(
                new UAssetAPI.FieldTypes.FArrayProperty
                {
                    SerializedType = new FName(asset, "ArrayProperty"),
                    Name = new FName(asset, list),
                    Flags = one.Flags,
                    ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                    ElementSize = 16,
                    PropertyFlags = one.PropertyFlags,
                    RepNotifyFunc = new FName(asset, "None"),
                    BlueprintReplicationCondition = UAssetAPI.FieldTypes
                        .ELifetimeCondition.COND_None,
                    Inner = new UAssetAPI.FieldTypes.FStructProperty
                    {
                        SerializedType = new FName(asset, "StructProperty"),
                        Name = new FName(asset, list),
                        Flags = EObjectFlags.RF_Public,
                        ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                        ElementSize = 16,
                        PropertyFlags = EPropertyFlags.CPF_None,
                        RepNotifyFunc = new FName(asset, "None"),
                        BlueprintReplicationCondition = UAssetAPI.FieldTypes
                            .ELifetimeCondition.COND_None,
                        Struct = one.Struct,
                    },
                }).ToArray();
        }
        var all = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, list),
        };
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_SetArray
        {
            AssigningProperty = all,
            Elements = held.ToArray(),
        });
        int owner = EnsureAssetImport(asset,
            "/Script/Astro/InterruptPowerConnectionComponent", "Class",
            "/Script/CoreUObject").Index;
        var slots = Pointer(owner, "PowerSlots");
        var target = new UAssetAPI.Kismet.Bytecode.Expressions
            .EX_InstanceVariable { Variable = slots };
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = slots,
            Variable = new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
            {
                ObjectExpression = new UAssetAPI.Kismet.Bytecode.Expressions
                    .EX_InstanceVariable { Variable = Pointer(classIndex, part) },
                Offset = (uint)SizeOf(asset, target),
                RValuePointer = slots,
                ContextExpression = target,
            },
            Expression = all,
        });
    }

    // ---- Power totals of the network a cable plug is joined to ----------
    int ReserveNetLabel()
    {
        netLabels.Add(-1);
        return netLabels.Count - 1;
    }

    void PlaceNetLabel(int label) => netLabels[label] = body.Count;

    UAssetAPI.Kismet.Bytecode.KismetExpression TempBool(string name)
    {
        switchesUnsaved.Add(name);
        return Switch(name);
    }

    KismetPropertyPointer OwnerPointer(string ownerPath, string className,
        string name)
    {
        int owner = EnsureAssetImport(asset, ownerPath, className,
            "/Script/CoreUObject").Index;
        asset.AddNameReference(new FString(name));
        var path = new FFieldPath(new[] { new FName(asset, name) },
            new FPackageIndex(owner), asset.Exports.Count);
        return new KismetPropertyPointer(path);
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression FloatMember(string name)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = Pointer(classIndex, name),
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression NetEntityRef()
    {
        var link = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = OwnerPointer("/Script/Astro/PhysicalItem", "Class",
                "EntityLinkComponent"),
        };
        var pointer = OwnerPointer("/Script/Astro/ActorEntityLinkComponent",
            "Class", "EntityRef");
        var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = pointer,
        };
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = link,
            Offset = (uint)SizeOf(asset, read),
            RValuePointer = pointer,
            ContextExpression = read,
        };
    }

    UAssetAPI.Kismet.Bytecode.KismetExpression NetNodeStruct()
        => PureCall("/Script/Astro", "StreamingPowerNodeComponentContainer",
            "FindStreamingPowerNodeComponent", NetEntityRef(),
            TempBool("AOYNetFound"));

    UAssetAPI.Kismet.Bytecode.KismetExpression NetArray(string field)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_StructMemberContext
        {
            StructExpression = NetNodeStruct(),
            StructMemberExpression = OwnerPointer(
                "/Script/Astro/StreamingPowerNodeComponent", "ScriptStruct",
                field),
        };

    UAssetAPI.Kismet.Bytecode.KismetExpression PowerReadFrom(
        UAssetAPI.Kismet.Bytecode.KismetExpression component, string name)
    {
        var pointer = PowerProperty(name);
        var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
        {
            Variable = pointer,
        };
        return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = component,
            Offset = (uint)SizeOf(asset, read),
            RValuePointer = pointer,
            ContextExpression = read,
        };
    }

    void EmitNetSum(string member, string arrayField, string prop,
        bool negate)
    {
        PowerNumber(member, false);          // add the hidden number member
        PowerNumber("AOYNetIndex", false);
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, member),
            Variable = FloatMember(member),
            Expression = FloatConst(0f),
        });
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, "AOYNetIndex"),
            Variable = FloatMember("AOYNetIndex"),
            Expression = FloatConst(0f),
        });
        int loop = ReserveNetLabel();
        PlaceNetLabel(loop);
        int finish = ReserveNetLabel();
        var condition = MathCall("Less_FloatFloat",
            FloatMember("AOYNetIndex"),
            MathCall("Conv_IntToFloat",
                ArrayCall("Array_Length", NetArray(arrayField))));
        var exit = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
        {
            BooleanExpression = condition,
        };
        body.Add(exit);
        netPatches.Add((exit, finish));
        var element = new UAssetAPI.Kismet.Bytecode.Expressions.EX_ArrayGetByRef
        {
            ArrayVariable = NetArray(arrayField),
            ArrayIndex = MathCall("FFloor", FloatMember("AOYNetIndex")),
        };
        var value = PowerReadFrom(element, prop);
        if (negate)
            value = MathCall("Multiply_FloatFloat", value, FloatConst(-1f));
        value = MathCall("FMax", value, FloatConst(0f));
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, member),
            Variable = FloatMember(member),
            Expression = MathCall("Add_FloatFloat", FloatMember(member),
                value),
        });
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
        {
            Value = Pointer(classIndex, "AOYNetIndex"),
            Variable = FloatMember("AOYNetIndex"),
            Expression = MathCall("Add_FloatFloat",
                FloatMember("AOYNetIndex"), FloatConst(1f)),
        });
        var back = new UAssetAPI.Kismet.Bytecode.Expressions.EX_Jump();
        body.Add(back);
        netPatches.Add((back, loop));
        PlaceNetLabel(finish);
    }

    void EnsureNetPower()
    {
        if (netPowerReady) return;
        netPowerReady = true;
        EmitNetSum("AOYNetGenerated", "PowerGenerators", "NetPowerOutput",
            false);
        EmitNetSum("AOYNetConsumed", "PowerConsumers", "NetPowerOutput",
            true);
        EmitNetSum("AOYNetStored", "Batteries", "CurrentCharge", false);
    }

    void DestroyActorExpression(UAssetAPI.Kismet.Bytecode.KismetExpression actor)
    {
        var destroy = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                "/Script/Engine", "Actor", "K2_DestroyActor")),
            Parameters = Array.Empty<UAssetAPI.Kismet.Bytecode.KismetExpression>(),
        };
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
        {
            ObjectExpression = actor,
            Offset = (uint)SizeOf(asset, destroy),
            RValuePointer = new KismetPropertyPointer(new FFieldPath(
                Array.Empty<FName>(), new FPackageIndex(0),
                asset.Exports.Count)),
            ContextExpression = destroy,
        });
    }

    void StorageOp(System.Text.Json.JsonElement op)
    {
        string ioId = op.TryGetProperty("io", out var ioEl)
            ? ioEl.GetString() ?? "" : "";
        string action = op.TryGetProperty("action", out var actionEl)
            ? actionEl.GetString() ?? "remove" : "remove";
        LoadSlot(ioId);
        if (action == "add")
        {
            var item = BuildExpr(op.GetProperty("item"));
            body.Add(PureCall("/Script/Astro", "SlotStatics", "AddItem",
                SlotMember(ioId), item, IntConst(1), FloatConst(0f)));
        }
        else if (action == "remove" || action == "replace")
        {
            var index = MathCall("FFloor",
                BuildExpr(op.GetProperty("number")));
            DestroyActorExpression(SlotCall("GetSlotItem",
                SlotMember(ioId), index));
            if (action == "replace")
            {
                var item = BuildExpr(op.GetProperty("item"));
                body.Add(PureCall("/Script/Astro", "SlotStatics", "AddItem",
                    SlotMember(ioId), item, IntConst(1), FloatConst(0f)));
            }
        }
        else if (action == "modify")
        {
            var primary = SlotCall("GetSlotPrimaryItem", SlotMember(ioId));
            int physical = EnsureAssetImport(asset,
                "/Script/Astro/PhysicalItem", "Class",
                "/Script/CoreUObject").Index;
            asset.AddNameReference(new FString("ItemComponent"));
            var pointer = Pointer(physical, "ItemComponent");
            var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
            {
                Variable = pointer,
            };
            var component = new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
            {
                ObjectExpression = primary,
                Offset = (uint)SizeOf(asset, read),
                RValuePointer = pointer,
                ContextExpression = read,
            };
            body.Add(CallOn(component, "/Script/Astro", "ItemComponent",
                "SetAmountUsingFullness",
                BuildExpr(op.GetProperty("number")),
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_False()));
        }
        else
        {
            throw new InvalidOperationException(
                "Unknown storage action: " + action);
        }
    }

    // The game looks at creative mode once, when its mission manager starts:
    // in creative that loads no missions at all, and the backpack puts its
    // mission log away. So a new manager is started while the game thinks it
    // isn't in creative, with everything the old one had saved.
    void StartMissionsInCreative()
    {
        const string astro = "/Script/Astro";
        UAssetAPI.Kismet.Bytecode.KismetExpression Self()
            => new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self();
        UAssetAPI.Kismet.Bytecode.KismetExpression Yes(bool yes) => yes
            ? new UAssetAPI.Kismet.Bytecode.Expressions.EX_True()
            : new UAssetAPI.Kismet.Bytecode.Expressions.EX_False();
        FPackageIndex Type(string package, string name) => EnsureAssetImport(
            asset, package + "/" + name, "Class", "/Script/CoreUObject");
        UAssetAPI.Kismet.Bytecode.KismetExpression Manager() => PureCall(
            astro, "AstroStatics", "GetAstroMissionsManager", Self());
        UAssetAPI.Kismet.Bytecode.KismetExpression Valid(
            UAssetAPI.Kismet.Bytecode.KismetExpression what)
            => PureCall("/Script/Engine", "KismetSystemLibrary", "IsValid", what);
        UAssetAPI.Kismet.Bytecode.Expressions.EX_Context Of(
            UAssetAPI.Kismet.Bytecode.KismetExpression owner, string package,
            string type, string name)
        {
            var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
            {
                Variable = Pointer(Type(package, type).Index, name),
            };
            return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
            {
                ObjectExpression = owner, Offset = (uint)SizeOf(asset, read),
                RValuePointer = read.Variable, ContextExpression = read,
            };
        }
        // A call on something that hands nothing back.
        void Do(UAssetAPI.Kismet.Bytecode.KismetExpression owner, string package,
                string type, string name,
                params UAssetAPI.Kismet.Bytecode.KismetExpression[] values)
        {
            var call = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
            {
                StackNode = new FPackageIndex(
                    EnsureFunctionImport(package, type, name)),
                Parameters = values,
            };
            body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
            {
                ObjectExpression = owner, Offset = (uint)SizeOf(asset, call),
                RValuePointer = new KismetPropertyPointer(new FFieldPath(
                    Array.Empty<FName>(), new FPackageIndex(0),
                    asset.Exports.Count)),
                ContextExpression = call,
            });
        }
        // Tells everything that listens for it.
        void Announce(UAssetAPI.Kismet.Bytecode.Expressions.EX_Context signal,
                      string signature,
                      params UAssetAPI.Kismet.Bytecode.KismetExpression[] values)
            => body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMulticastDelegate
            {
                StackNode = EnsureAssetImport(asset,
                    astro + "/" + signature + "__DelegateSignature",
                    "DelegateFunction", "/Script/CoreUObject"),
                Delegate = signal, Parameters = values,
            });
        void Set(UAssetAPI.Kismet.Bytecode.KismetExpression to, bool yes)
            => body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
            {
                VariableExpression = to, AssignmentExpression = Yes(yes),
            });
        void Point(UAssetAPI.Kismet.Bytecode.KismetExpression to,
                   UAssetAPI.Kismet.Bytecode.KismetExpression what)
            => body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetObj
            {
                VariableExpression = to, AssignmentExpression = what,
            });
        UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot Unless(
            UAssetAPI.Kismet.Bytecode.KismetExpression condition)
        {
            var jump = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
            {
                BooleanExpression = condition,
            };
            body.Add(jump);
            return jump;
        }
        UAssetAPI.Kismet.Bytecode.KismetExpression Kept(string name)
        {
            var type = Type(astro, "AstroMissionsManager");
            var known = classExport.LoadedProperties
                ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>();
            if (known.All(p => p.Name.ToString() != name))
            {
                classExport.LoadedProperties = known.Append(MakeObjectVariable(
                    asset, name, type, EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_Transient)).ToArray();
                AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
                    type);
            }
            return new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
            {
                Variable = Pointer(classIndex, name),
            };
        }
        UAssetAPI.Kismet.Bytecode.KismetExpression Old() => Kept("AOYOldMissions");
        UAssetAPI.Kismet.Bytecode.KismetExpression New() => Kept("AOYNewMissions");
        UAssetAPI.Kismet.Bytecode.Expressions.EX_Context Mission(
            UAssetAPI.Kismet.Bytecode.KismetExpression owner, string name)
            => Of(owner, astro, "AstroMissionsManager", name);
        UAssetAPI.Kismet.Bytecode.KismetExpression World() => PureCall(
            "/Script/Engine", "GameplayStatics", "GetGameState", Self());
        UAssetAPI.Kismet.Bytecode.Expressions.EX_Context State(string name)
            => Of(World(), astro, "AstroGameState", name);
        UAssetAPI.Kismet.Bytecode.KismetExpression Nowhere()
            => new UAssetAPI.Kismet.Bytecode.Expressions.EX_TransformConst
            {
                Value = new FTransform
                {
                    Rotation = new FQuat(0, 0, 0, 1),
                    Translation = new FVector(0, 0, 0),
                    Scale3D = new FVector(1, 1, 1),
                },
            };

        var survival = Unless(PureCall(astro, "AstroStatics", "IsCreativeMode",
            Self()));
        var on = Unless(Mission(Manager(), "bMissionsDisabled"));
        var loaded = Unless(MathCall("Not_PreBool",
            Mission(Manager(), "bMissionsIntitialized")));
        Point(Old(), Manager());
        Set(State("bCreativeModeActive"), false);
        Point(New(), PureCall("/Script/Engine", "GameplayStatics",
            "BeginDeferredActorSpawnFromClass", Self(),
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_ObjectConst
            {
                Value = Type(astro, "AstroMissionsManager"),
            },
            Nowhere(),
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_ByteConst { Value = 1 },
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_NoObject()));
        var failed = Unless(Valid(New()));
        foreach (var saved in new[] { "CompletedMissions", "ActiveMissions",
                                      "CompletedCustomTags",
                                      "ReclaimableRewards" })
        {
            var to = Mission(New(), saved);
            body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
            {
                Value = to.RValuePointer, Variable = to,
                Expression = Mission(Old(), saved),
            });
        }
        // The game asks for its manager while that starts.
        Point(State("MissionsManager"), New());
        body.Add(PureCall("/Script/Engine", "GameplayStatics",
            "FinishSpawningActor", New(), Nowhere()));
        jumps.Add((failed, body.Count));
        Set(State("bCreativeModeActive"), true);
        var none = Unless(Valid(New()));
        Do(World(), astro, "AstroGameState", "OnRep_MissionsManager",
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_NoObject());
        // The mission log waits for the old one to say its missions are ready.
        Announce(Mission(Old(), "OnMissionsInitialized"), "Signal");
        Do(Old(), "/Script/Engine", "Actor", "K2_DestroyActor");
        jumps.Add((none, body.Count));
        jumps.Add((loaded, body.Count));
        Set(Mission(Manager(), "bMissionsDisabled"), false);
        // The log's screen says missions are off until this makes it look again.
        // The game also switches them off once more when the play starts.
        Announce(State("OnCreativeModeEnabledChanged"), "EnableSignal", Yes(true));
        jumps.Add((on, body.Count));

        UAssetAPI.Kismet.Bytecode.KismetExpression Player() => PureCall(astro,
            "AstroPlayStatics", "GetLocalPlayController", Self());
        UAssetAPI.Kismet.Bytecode.KismetExpression Astronaut() => CallOn(
            Player(), astro, "PlayController", "GetAstroCharacter");
        UAssetAPI.Kismet.Bytecode.KismetExpression Pack() => CallOn(
            Astronaut(), astro, "AstroCharacter", "GetBackpack");
        UAssetAPI.Kismet.Bytecode.KismetExpression Log()
            => Of(Pack(), astro, "Backpack", "MissionLogActor");
        UAssetAPI.Kismet.Bytecode.KismetExpression LogRoot() => CallOn(Log(),
            "/Script/Engine", "Actor", "K2_GetRootComponent");
        var stops = new[] { Unless(Valid(Player())), Unless(Valid(Astronaut())),
            Unless(Valid(Pack())), Unless(Valid(Log())),
            Unless(MathCall("Not_PreBool", Of(LogRoot(), "/Script/Engine",
                "SceneComponent", "bVisible"))) };
        Do(LogRoot(), "/Script/Engine", "SceneComponent", "SetVisibility",
            Yes(true), Yes(true));
        Do(Log(), "/Script/Engine", "Actor", "SetActorEnableCollision",
            Yes(true));
        foreach (var stop in stops.Append(survival))
            jumps.Add((stop, body.Count));
    }

    void EmitOps(System.Text.Json.JsonElement ops)
    {
        foreach (var op in ops.EnumerateArray())
        {
            if (op.TryGetProperty("if", out var cond))
            {
                var jump = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
                {
                    BooleanExpression = BuildExpr(cond),
                };
                body.Add(jump);
                if (op.TryGetProperty("then", out var thenOps))
                    EmitOps(thenOps);
                jumps.Add((jump, body.Count));
            }
            else if (op.TryGetProperty("destroy", out _))
            {
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_VirtualFunction
                {
                    VirtualFunctionName = new FName(asset, "K2_DestroyActor"),
                    Parameters = Array.Empty<UAssetAPI.Kismet.Bytecode.KismetExpression>(),
                });
            }
            else if (op.TryGetProperty("add_key", out var addedKey))
            {
                // Adds to the list of keys in use, unless it is in there.
                int options = EnsureAssetImport(asset,
                    "/Script/Astro/AstroGameUserSettings", "Class",
                    "/Script/CoreUObject").Index;
                FName Word(string text)
                {
                    asset.AddNameReference(new FString(text));
                    return new FName(asset, text);
                }
                UAssetAPI.Kismet.Bytecode.KismetExpression Name(string text)
                    => new UAssetAPI.Kismet.Bytecode.Expressions.EX_NameConst
                    {
                        Value = Word(text),
                    };
                UAssetAPI.Kismet.Bytecode.KismetExpression No()
                    => new UAssetAPI.Kismet.Bytecode.Expressions.EX_False();
                var list = new UAssetAPI.Kismet.Bytecode.Expressions
                    .EX_InstanceVariable
                {
                    Variable = Pointer(options, "ActiveActionMappings"),
                };
                body.Add(PureCall("/Script/Engine", "KismetArrayLibrary",
                    "Array_AddUnique",
                    new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                    {
                        ObjectExpression = PureCall("/Script/Astro",
                            "AstroGameUserSettings",
                            "GetAstroGameUserSettings"),
                        Offset = (uint)SizeOf(asset, list),
                        RValuePointer = Pointer(options, "ActiveActionMappings"),
                        ContextExpression = list,
                    },
                    new UAssetAPI.Kismet.Bytecode.Expressions.EX_StructConst
                    {
                        Struct = EnsureAssetImport(asset,
                            "/Script/Engine/InputActionKeyMapping",
                            "ScriptStruct", "/Script/CoreUObject"),
                        StructSize = 40,
                        // Its name, Shift, Ctrl, Alt, Cmd and the key.
                        Value = new[]
                        {
                            Name(op.GetProperty("action").GetString()!),
                            No(), No(), No(), No(),
                            new UAssetAPI.Kismet.Bytecode.Expressions
                                .EX_StructConst
                            {
                                Struct = EnsureAssetImport(asset,
                                    "/Script/InputCore/Key", "ScriptStruct",
                                    "/Script/CoreUObject"),
                                StructSize = 24,
                                Value = new[] { Name(addedKey.GetString()!) },
                            },
                        },
                    }));
            }
            else if (op.TryGetProperty("toggle", out var toggle))
            {
                string name = toggle.GetString()!;
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                {
                    VariableExpression = Switch(name),
                    AssignmentExpression = MathCall("Not_PreBool",
                        Switch(name)),
                });
            }
            else if (op.TryGetProperty("movable", out var movable))
            {
                // The game's own switch for whether it can be picked up.
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                {
                    VariableExpression = new UAssetAPI.Kismet.Bytecode
                        .Expressions.EX_InstanceVariable
                    {
                        Variable = OwnerPointer("/Script/Astro/PhysicalItem",
                            "Class", "IsMovable"),
                    },
                    AssignmentExpression = BuildExpr(movable),
                });
            }
            else if (op.TryGetProperty("set", out var setName))
            {
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                {
                    VariableExpression = Switch(setName.GetString()!),
                    AssignmentExpression = BuildExpr(op.GetProperty("value")),
                });
            }
            else if (op.TryGetProperty("set_var", out var varSet))
            {
                string name = varSet.GetString()!;
                var value = BuildExpr(op.GetProperty("value"));
                if (op.TryGetProperty("type", out var varType)
                    && (varType.GetString() ?? "") == "bool")
                {
                    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                    {
                        VariableExpression = Switch(name),
                        AssignmentExpression = value,
                    });
                }
                else
                {
                    if (ExprType(op.GetProperty("value")) == "int")
                        value = MathCall("Conv_IntToFloat", value);
                    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
                    {
                        Value = Pointer(classIndex, name),
                        Variable = PowerNumber(name, true),
                        Expression = value,
                    });
                }
            }
            else if (op.TryGetProperty("timer", out var timerName))
            {
                string name = timerName.GetString()!;
                // Seconds are counted on the item itself.
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
                {
                    Value = Pointer(classIndex, name),
                    Variable = PowerNumber(name, false),
                    Expression = MathCall("Add_FloatFloat",
                        PowerNumber(name, false), DeltaSeconds()),
                });
                var seconds = BuildExpr(op.GetProperty("seconds"));
                if (ExprType(op.GetProperty("seconds")) == "int")
                    seconds = MathCall("Conv_IntToFloat", seconds);
                var tick = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
                {
                    BooleanExpression = MathCall("GreaterEqual_FloatFloat",
                        PowerNumber(name, false), seconds),
                };
                body.Add(tick);
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
                {
                    Value = Pointer(classIndex, name),
                    Variable = PowerNumber(name, false),
                    Expression = MathCall("Subtract_FloatFloat",
                        PowerNumber(name, false), seconds),
                });
                if (op.TryGetProperty("then", out var thenOps))
                    EmitOps(thenOps);
                jumps.Add((tick, body.Count));
            }
            else if (op.TryGetProperty("prompt", out var promptNumber))
            {
                int item = EnsureAssetImport(asset,
                    "/Script/Astro/PhysicalItem", "Class",
                    "/Script/CoreUObject").Index;
                asset.AddNameReference(new FString("AOY_Prompt"));
                var show = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
                {
                    StackNode = new FPackageIndex(EnsureFunctionImport(
                        "/Script/Astro", "TooltipComponent",
                        "UpdateWidgetOverrideDisplayData")),
                    Parameters = new UAssetAPI.Kismet.Bytecode.KismetExpression[]
                    {
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_NameConst
                        {
                            Value = new FName(asset, "AOY_Prompt"),
                        },
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                        {
                            Variable = Pointer(classIndex,
                                "AOYPrompt" + promptNumber.GetInt32()),
                        },
                    },
                };
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                {
                    ObjectExpression =
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                        {
                            Variable = Pointer(item, "TooltipComponent"),
                        },
                    Offset = (uint)SizeOf(asset, show),
                    RValuePointer = new KismetPropertyPointer(new FFieldPath(
                        Array.Empty<FName>(), new FPackageIndex(0),
                        asset.Exports.Count)),
                    ContextExpression = show,
                });
            }
            else if (op.TryGetProperty("storage_io", out var storage))
                StorageOp(storage);
            else if (op.TryGetProperty("set_attr", out var attrEl))
            {
                string attribute = attrEl.GetString() ?? "title";
                string words = op.TryGetProperty("text", out var wordsEl)
                    ? wordsEl.GetString() ?? "" : "";
                UAssetAPI.Kismet.Bytecode.KismetExpression ItemTypeCDO()
                    => CallOn(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self(),
                        "/Script/Astro", "PhysicalItem",
                        "GetFunctionalItemTypeCDO");
                int symbolClass = EnsureAssetImport(asset,
                    "/Script/Astro/ControlSymbol", "Class",
                    "/Script/CoreUObject").Index;
                void SetItemWords(string propName, string value)
                {
                    var propPointer = Pointer(symbolClass, propName);
                    var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                    {
                        Variable = propPointer,
                    };
                    var where = new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                    {
                        ObjectExpression = ItemTypeCDO(),
                        Offset = (uint)SizeOf(asset, read),
                        RValuePointer = propPointer,
                        ContextExpression = read,
                    };
                    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
                    {
                        Value = propPointer,
                        Variable = where,
                        Expression = TextConst(value),
                    });
                }
                int physicalItem = EnsureAssetImport(asset,
                    "/Script/Astro/PhysicalItem", "Class",
                    "/Script/CoreUObject").Index;
                UAssetAPI.Kismet.Bytecode.KismetExpression TooltipComponent()
                    => new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                    {
                        Variable = Pointer(physicalItem, "TooltipComponent"),
                    };
                void TooltipCall(string function,
                    params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
                {
                    var call = new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
                    {
                        StackNode = new FPackageIndex(EnsureFunctionImport(
                            "/Script/Astro", "TooltipComponent", function)),
                        Parameters = parameters,
                    };
                    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                    {
                        ObjectExpression = TooltipComponent(),
                        Offset = (uint)SizeOf(asset, call),
                        RValuePointer = new KismetPropertyPointer(new FFieldPath(
                            Array.Empty<FName>(), new FPackageIndex(0),
                            asset.Exports.Count)),
                        ContextExpression = call,
                    });
                }
                void UpdateOverride(string function)
                {
                    var skip = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
                    {
                        BooleanExpression = CallOn(TooltipComponent(),
                            "/Script/Astro", "TooltipComponent",
                            "HasTooltipOverride", NameConst("AOY_Prompt")),
                    };
                    body.Add(skip);
                    TooltipCall(function, NameConst("AOY_Prompt"),
                        TextConst(words));
                    jumps.Add((skip, body.Count));
                }
                if (attribute == "title")
                {
                    SetItemWords("Name", words);
                    SetItemWords("AllCapsName", words.ToUpperInvariant());
                    TooltipCall("SetTooltipTitle", TextConst(words));
                }
                else if (attribute == "description")
                {
                    SetItemWords("Description", words);
                    UpdateOverride("UpdateWidgetOverrideDescriptionText");
                }
                else if (attribute == "subtitle")
                {
                    SetItemWords("TooltipSubtitle", words);
                    UpdateOverride("UpdateWidgetOverrideSubtitleText");
                }
                else
                {
                    throw new InvalidOperationException(
                        "Unknown attribute: " + attribute);
                }
            }
            else if (op.TryGetProperty("missions", out var missionRule))
            {
                bool missionsOn = missionRule.GetProperty("enabled").GetBoolean();
                bool inCreative = missionRule.GetProperty("in_creative").GetBoolean();
                UAssetAPI.Kismet.Bytecode.KismetExpression Manager()
                    => PureCall("/Script/Astro", "AstroStatics",
                        "GetAstroMissionsManager",
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self());
                var noManager = new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
                {
                    BooleanExpression = PureCall("/Script/Engine",
                        "KismetSystemLibrary", "IsValid", Manager()),
                };
                body.Add(noManager);
                if (missionsOn && inCreative)
                {
                    StartMissionsInCreative();
                    jumps.Add((noManager, body.Count));
                    continue;
                }
                int managerClass = EnsureAssetImport(asset,
                    "/Script/Astro/AstroMissionsManager", "Class",
                    "/Script/CoreUObject").Index;
                var pointer = Pointer(managerClass, "bMissionsDisabled");
                var read = new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                {
                    Variable = pointer,
                };
                var where = new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                {
                    ObjectExpression = Manager(),
                    Offset = (uint)SizeOf(asset, read),
                    RValuePointer = pointer,
                    ContextExpression = read,
                };
                UAssetAPI.Kismet.Bytecode.KismetExpression wanted;
                if (!missionsOn)
                    wanted = new UAssetAPI.Kismet.Bytecode.Expressions.EX_True();
                else
                    wanted = PureCall("/Script/Astro", "AstroStatics",
                        "IsCreativeMode",
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self());
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
                {
                    VariableExpression = where,
                    AssignmentExpression = wanted,
                });
                jumps.Add((noManager, body.Count));
            }
            else if (op.TryGetProperty("cut_power", out var cutPower))
                CutPower(cutPower.GetString() ?? "",
                    op.GetProperty("slots").EnumerateArray()
                        .Select(s => s.GetString() ?? "").ToArray());
            else if (op.TryGetProperty("power_apply", out var powerApply))
                ApplyPower(powerApply.GetProperty("both").GetBoolean(),
                    powerApply.GetProperty("keep").GetBoolean());
            else if (op.TryGetProperty("power_set", out var powerSet))
            {
                var amount = BuildExpr(powerSet.GetProperty("amount"));
                if (ExprType(powerSet.GetProperty("amount")) == "int")
                    amount = MathCall("Conv_IntToFloat", amount);
                string powerModeName =
                    powerSet.TryGetProperty("mode", out var powerMode)
                        ? (powerMode.GetString() ?? "") : "";
                if (powerModeName == "take")
                    amount = MathCall("Multiply_FloatFloat", amount,
                        FloatConst(-1f));
                else if (powerModeName == "choose")
                {
                    // Mode pin: 1 gives power, 2 takes power, else 0 (off).
                    var picked = MathCall("FFloor",
                        BuildExpr(powerSet.GetProperty("choose")));
                    amount = MathCall("SelectFloat",
                        MathCall("Multiply_FloatFloat", amount,
                            FloatConst(-1f)),
                        MathCall("SelectFloat", amount, FloatConst(0f),
                            MathCall("EqualEqual_IntInt", picked,
                                IntConst(1))),
                        MathCall("EqualEqual_IntInt", picked, IntConst(2)));
                }
                // Applied once at the end of the frame, so several IOs in a
                // row don't switch the item's power on and off.
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Let
                {
                    Value = Pointer(classIndex, "AOYPower"),
                    Variable = PowerNumber("AOYPower",
                        powerSet.TryGetProperty("keep", out _)),
                    Expression = amount,
                });
            }
            else if (op.TryGetProperty("call", out var call))
            {
                string path = call.GetString() ?? "";
                var bits = path.Split('/', StringSplitOptions.RemoveEmptyEntries);
                if (bits.Length < 3)
                    throw new InvalidOperationException(
                        "call must be <package>/<class>/<function>: " + path);
                string funcName = bits[^1];
                string className = bits[^2];
                string classPath = "/" + string.Join('/', bits[..^2]);
                body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
                {
                    StackNode = new FPackageIndex(
                        EnsureFunctionImport(classPath, className, funcName)),
                    Parameters = Array.Empty<UAssetAPI.Kismet.Bytecode.KismetExpression>(),
                });
            }
            else
            {
                throw new InvalidOperationException("Unsupported op");
            }
        }
    }

    if (bodyJson != null)
    {
        using var doc = System.Text.Json.JsonDocument.Parse(bodyJson,
            new System.Text.Json.JsonDocumentOptions { MaxDepth = 256 });
        if (doc.RootElement.TryGetProperty("switches_on", out var startOn))
            foreach (var name in startOn.EnumerateArray())
                switchesOn.Add(name.GetString() ?? "");
        if (doc.RootElement.TryGetProperty("switches_unsaved", out var unsaved))
            foreach (var name in unsaved.EnumerateArray())
                switchesUnsaved.Add(name.GetString() ?? "");
        if (doc.RootElement.TryGetProperty("ops", out var opsEl))
        {
            // Totals are worked out once when the logic runs, even when the
            // first read of them sits inside an If branch.
            if (opsEl.GetRawText().Contains("\"power_total\""))
                EnsureNetPower();
            EmitOps(opsEl);
        }
    }
    else if (bodySpec == "gt-destroy")
    {
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
        {
            BooleanExpression = MathCall("Greater_IntInt", IntConst(2), IntConst(1)),
        });
        var jump = (UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot)body[0];
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_FinalFunction
        {
            StackNode = new FPackageIndex(
                EnsureFunctionImport("/Script/Engine", "Actor", "K2_DestroyActor")),
            Parameters = Array.Empty<UAssetAPI.Kismet.Bytecode.KismetExpression>(),
        });
        jumps.Add((jump, body.Count));
    }

    // GetBodySlotLegacy hands back one of the item's own slots.
    UAssetAPI.Kismet.Bytecode.KismetExpression result =
        new UAssetAPI.Kismet.Bytecode.Expressions.EX_Nothing();
    string? returnedSlot = null;
    if (bodyJson != null)
    {
        using var returned = System.Text.Json.JsonDocument.Parse(bodyJson);
        if (returned.RootElement.TryGetProperty("return_slot", out var slotEl))
            returnedSlot = slotEl.GetString();
    }
    if (returnedSlot != null)
    {
        asset.AddNameReference(new FString("ReturnValue"));
        int functionIndex = existingFunction != null
            ? asset.Exports.IndexOf(existingFunction) + 1
            : asset.Exports.Count + 1;
        result = new UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalOutVariable
        {
            Variable = Pointer(functionIndex, "ReturnValue"),
        };
        body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetObj
        {
            VariableExpression = result,
            AssignmentExpression =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
                {
                    Variable = Pointer(classIndex, returnedSlot),
                },
        });
    }
    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Return
    {
        ReturnExpression = result,
    });
    body.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_EndOfScript());

    // Sizes are independent of the jump values, so measure once, then patch.
    var offsets = new int[body.Count + 1];
    for (int i = 0; i < body.Count; i++)
        offsets[i + 1] = offsets[i] + SizeOf(asset, body[i]);
    foreach (var (node, target) in jumps)
        node.CodeOffset = (uint)offsets[Math.Min(target, body.Count)];
    foreach (var (node, label) in netPatches)
    {
        int at = netLabels[label];
        uint offset = (uint)offsets[Math.Min(
            at < 0 ? body.Count : at, body.Count)];
        if (node is UAssetAPI.Kismet.Bytecode.Expressions.EX_Jump jump)
            jump.CodeOffset = offset;
        else if (node is UAssetAPI.Kismet.Bytecode.Expressions.EX_JumpIfNot
                     conditional)
            conditional.CodeOffset = offset;
    }
    int totalSize = offsets[^1];

    bool isTickEvent = fnName == "ReceiveTick";
    int superFunctionRef = 0;
    EFunctionFlags functionFlags = EFunctionFlags.FUNC_Public
        | EFunctionFlags.FUNC_BlueprintCallable;
    if (isTickEvent)
    {
        superFunctionRef = EnsureFunctionImport("/Script/Engine", "Actor",
            "ReceiveTick");
        functionFlags = EFunctionFlags.FUNC_Event | EFunctionFlags.FUNC_Public
            | EFunctionFlags.FUNC_BlueprintEvent;
    }
    if (fnName == "UserConstructionScript")
    {
        superFunctionRef = EnsureFunctionImport("/Script/Engine", "Actor",
            fnName);
        functionFlags = EFunctionFlags.FUNC_Event | EFunctionFlags.FUNC_Public
            | EFunctionFlags.FUNC_BlueprintCallable
            | EFunctionFlags.FUNC_BlueprintEvent;
    }
    if (returnedSlot != null)
    {
        superFunctionRef = EnsureFunctionImport("/Script/Astro",
            "PhysicalItem", fnName);
        functionFlags = EFunctionFlags.FUNC_Event | EFunctionFlags.FUNC_Public
            | EFunctionFlags.FUNC_HasOutParms
            | EFunctionFlags.FUNC_BlueprintCallable
            | EFunctionFlags.FUNC_BlueprintEvent | EFunctionFlags.FUNC_Const;
    }
    var defaultFunction = EnsureDefaultObjectImport(asset,
        "Default__Function", "Function", "/Script/CoreUObject",
        "/Script/CoreUObject");
    var functionExport = existingFunction ?? new FunctionExport(classExport);
    functionExport.ObjectName = new FName(asset, fnName);
    functionExport.OuterIndex = new FPackageIndex(classIndex);
    functionExport.ClassIndex = functionClass;
    functionExport.TemplateIndex = defaultFunction;
    functionExport.SuperStruct = superFunctionRef != 0
        ? new FPackageIndex(superFunctionRef) : new FPackageIndex(0);
    functionExport.FunctionFlags = functionFlags;
    functionExport.Data ??= new List<PropertyData>();
    functionExport.Field ??= new UAssetAPI.FieldTypes.UField
    {
        Next = new FPackageIndex(0),
    };
    functionExport.Children ??= Array.Empty<FPackageIndex>();
    functionExport.LoadedProperties ??= Array.Empty<UAssetAPI.FieldTypes.FProperty>();
    if (returnedSlot != null)
    {
        var slotType = EnsureAssetImport(asset,
            "/Script/Astro/ChildSlotComponent", "Class", "/Script/CoreUObject");
        functionExport.LoadedProperties = new[]
        {
            (UAssetAPI.FieldTypes.FProperty)MakeObjectVariable(asset,
                "ReturnValue", slotType, EPropertyFlags.CPF_Parm
                | EPropertyFlags.CPF_OutParm | EPropertyFlags.CPF_ReturnParm
                | EPropertyFlags.CPF_InstancedReference),
        };
        functionExport.LoadedProperties[0].Flags = EObjectFlags.RF_Public;
    }
    functionExport.ScriptBytecode = body.ToArray();
    functionExport.ScriptBytecodeSize = totalSize;
    functionExport.SuperIndex = new FPackageIndex(superFunctionRef);
    functionExport.ObjectFlags = EObjectFlags.RF_Public;
    // UFunction::Serialize ends with EventGraphFunction and
    // EventGraphCallOffset. Without them the game reads past the function and
    // crashes while loading.
    functionExport.Extras = new byte[FunctionTailSize];
    // Everything the bytecode mentions has to be loaded before it is.
    functionExport.CreateBeforeSerializationDependencies.Clear();
    functionExport.SerializationBeforeSerializationDependencies.Clear();
    foreach (var value in functionExport.LoadedProperties
                 .OfType<UAssetAPI.FieldTypes.FObjectProperty>())
        AddPreloadDep(functionExport.CreateBeforeSerializationDependencies,
            value.PropertyClass);
    AddPreloadDep(functionExport.SerializationBeforeSerializationDependencies,
        new FPackageIndex(superFunctionRef));
    var mentioned = new SortedSet<int>();
    foreach (var expression in body)
        CollectImports(expression, mentioned);
    foreach (int index in mentioned.Reverse())
        AddPreloadDep(
            asset.Imports[-index - 1].ClassName.ToString() == "ScriptStruct"
                ? functionExport.SerializationBeforeSerializationDependencies
                : functionExport.CreateBeforeSerializationDependencies,
            new FPackageIndex(index));
    AddPreloadDep(functionExport.CreateBeforeCreateDependencies,
        new FPackageIndex(classIndex));
    if (superFunctionRef != 0)
        AddPreloadDep(functionExport.CreateBeforeCreateDependencies,
            new FPackageIndex(superFunctionRef));
    int fnIndex;
    if (existingFunction == null)
    {
        asset.Exports.Add(functionExport);
        fnIndex = asset.Exports.Count;
    }
    else
    {
        fnIndex = asset.Exports.IndexOf(existingFunction) + 1;
    }
    // UClass::FindFunctionByName looks in FuncMap, so register the function.
    var fnKey = new FName(asset, fnName);
    classExport.FuncMap ??= new TMap<FName, FPackageIndex>();
    classExport.FuncMap[fnKey] = new FPackageIndex(fnIndex);
    classExport.Children ??= Array.Empty<FPackageIndex>();
    if (classExport.Children.All(c => c.Index != fnIndex))
    {
        classExport.Children = classExport.Children
            .Append(new FPackageIndex(fnIndex)).ToArray();
    }
    AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
        new FPackageIndex(fnIndex));
    if (isTickEvent)
    {
        var cdo = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
            e.ObjectName.ToString().StartsWith("Default__", StringComparison.Ordinal)
            && e.ObjectName.ToString().EndsWith("_C", StringComparison.Ordinal));
        if (cdo != null)
        {
            cdo.Data ??= new List<PropertyData>();
            asset.AddNameReference(new FString("PrimaryActorTick"));
            asset.AddNameReference(new FString("ActorTickFunction"));
            asset.AddNameReference(new FString("bCanEverTick"));
            var tickProp = cdo.Data.OfType<StructPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "PrimaryActorTick");
            if (tickProp == null)
            {
                tickProp = new StructPropertyData(
                    new FName(asset, "PrimaryActorTick"),
                    new FName(asset, "ActorTickFunction"));
                cdo.Data.Add(tickProp);
            }
            var canTick = tickProp.Value.OfType<BoolPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "bCanEverTick");
            if (canTick == null)
            {
                tickProp.Value.Add(new BoolPropertyData(
                    new FName(asset, "bCanEverTick"))
                {
                    Value = true,
                });
            }
            else
            {
                canTick.Value = true;
            }
        }
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, function = fnName, statements = body.Count,
        size = totalSize, exports = asset.Exports.Count,
    }));
    return 0;
}

// Turns a custom slot type's chosen fit spots into the game's own slot
// pieces: a scene component in the middle of each spot, the slot tree that
// UserConstructionScript hands to the game, and AcceptsItem so only the item
// sizes the person picked can go in.
// For one of the game's own slots the spec has "refused" instead: the slot
// keeps its size, its places and its own rules (and its tree, when "tree" is
// null), and only turns away items of the refused sizes.
if (command == "bp-slot-tree")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade bp-slot-tree <file.uasset> <tree.json>");
        return 2;
    }
    System.Text.Json.JsonDocument specDoc;
    try
    {
        specDoc = System.Text.Json.JsonDocument.Parse(
            File.ReadAllText(args[2]));
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Could not read slot tree: {ex.Message}");
        return 2;
    }
    var spec = specDoc.RootElement;
    if (spec.ValueKind != System.Text.Json.JsonValueKind.Object
        || !spec.TryGetProperty("tree", out var treeEl))
    {
        Console.Error.WriteLine(
            "Slot tree JSON must be an object with a 'tree'.");
        return 2;
    }
    int slotTier = spec.TryGetProperty("slot_tier", out var tierEl)
        && tierEl.TryGetInt32(out int tierValue) ? tierValue : 1;
    System.Text.Json.JsonElement? allowedEl =
        spec.TryGetProperty("allowed", out var allowed) ? allowed : null;
    bool gameSlot = spec.TryGetProperty("refused", out var refusedEl)
        && refusedEl.ValueKind == System.Text.Json.JsonValueKind.Array;
    var refusedTiers = new List<int>();
    if (gameSlot)
        foreach (var item in refusedEl.EnumerateArray())
            if (item.TryGetInt32(out int refusedTier))
                refusedTiers.Add(refusedTier);
    var classExport = asset.Exports.OfType<ClassExport>()
        .FirstOrDefault(e => e.ObjectName.ToString().EndsWith("_C"));
    if (classExport == null)
    {
        Console.Error.WriteLine("No Blueprint class export found.");
        return 4;
    }
    int classIndex = asset.Exports.IndexOf(classExport) + 1;
    foreach (var knownName in new[]
             {
                 "ArrayProperty", "ObjectProperty", "IntProperty",
                 "BoolProperty", "FloatProperty", "StructProperty",
                 "NameProperty", "SceneComponent", "Subslot", "MakeSubslot",
                 "SubSlot", "SlotTier", "SlotTierCount",
                 "UserConstructionScript", "AcceptsItem", "Item",
                 "ReturnValue", "ToolMoveTier", "PhysicalItem", "ItemSlot",
                 "None",
             })
        asset.AddNameReference(new FString(knownName));
    var releaseGuid = CustomVersion.GetCustomVersionGuidFromFriendlyName(
        "FReleaseObjectVersion");
    int requiredRelease = (int)UAssetAPI.CustomVersions
        .FReleaseObjectVersion.FFieldPathOwnerSerialization;
    var releaseEntry = asset.CustomVersionContainer
        .FirstOrDefault(v => v.Key == releaseGuid);
    if (releaseEntry == null)
        asset.CustomVersionContainer.Add(
            new CustomVersion(releaseGuid, requiredRelease));
    else if (releaseEntry.Version < requiredRelease)
        releaseEntry.Version = requiredRelease;

    var functionClass = EnsureAssetImport(asset,
        "/Script/CoreUObject/Function", "Class", "/Script/CoreUObject");
    var defaultFunction = EnsureDefaultObjectImport(asset,
        "Default__Function", "Function", "/Script/CoreUObject",
        "/Script/CoreUObject");
    int EnsureFunctionImport(string classPath, string className,
                             string funcName)
    {
        var classRef = EnsureAssetImport(asset, classPath + "/" + className,
            "Class", "/Script/CoreUObject");
        for (int i = 0; i < asset.Imports.Count; i++)
        {
            var imp = asset.Imports[i];
            if (imp.ObjectName.ToString() == funcName
                && imp.ClassName?.ToString() == "Function"
                && imp.OuterIndex.Index == classRef.Index)
                return -i - 1;
        }
        return asset.AddImport(new Import("/Script/CoreUObject", "Function",
            classRef, funcName, false, asset)).Index;
    }
    static int SizeOf(UAsset a,
                      UAssetAPI.Kismet.Bytecode.KismetExpression e)
    {
        using var ms = new MemoryStream();
        using var writer = new AssetBinaryWriter(ms, a);
        return e.Write(writer) + 1;
    }
    KismetPropertyPointer Ptr(int owner, string name)
    {
        asset.AddNameReference(new FString(name));
        return new KismetPropertyPointer(new FFieldPath(
            new[] { new FName(asset, name) }, new FPackageIndex(owner),
            asset.Exports.Count + 2));
    }
    KismetPropertyPointer OwnerPtr(string ownerPath, string className,
                                   string name)
    {
        int owner = EnsureAssetImport(asset, ownerPath, className,
            "/Script/CoreUObject").Index;
        asset.AddNameReference(new FString(name));
        return new KismetPropertyPointer(new FFieldPath(
            new[] { new FName(asset, name) }, new FPackageIndex(owner),
            asset.Exports.Count + 2));
    }
    UAssetAPI.Kismet.Bytecode.KismetExpression IntConst(int value)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_IntConst
            { Value = value };
    UAssetAPI.Kismet.Bytecode.KismetExpression MathCall(string func,
        params UAssetAPI.Kismet.Bytecode.KismetExpression[] parameters)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMath
        {
            StackNode = new FPackageIndex(EnsureFunctionImport(
                "/Script/Engine", "KismetMathLibrary", func)),
            Parameters = parameters,
        };
    var sceneClass = EnsureAssetImport(asset,
        "/Script/Engine/SceneComponent", "Class", "/Script/CoreUObject");
    var subslotClass = EnsureAssetImport(asset, "/Script/Astro/Subslot",
        "Class", "/Script/CoreUObject");
    var physicalClass = EnsureAssetImport(asset,
        "/Script/Astro/PhysicalItem", "Class", "/Script/CoreUObject");

    UAssetAPI.FieldTypes.FArrayProperty ArrayLocal(string name,
        FPackageIndex innerClass, bool instanced)
    {
        return new UAssetAPI.FieldTypes.FArrayProperty
        {
            SerializedType = new FName(asset, "ArrayProperty"),
            Name = new FName(asset, name),
            Flags = EObjectFlags.RF_Public,
            ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
            ElementSize = 16,
            PropertyFlags = EPropertyFlags.CPF_ConstParm
                | EPropertyFlags.CPF_ReferenceParm,
            RepNotifyFunc = new FName(asset, "None"),
            BlueprintReplicationCondition =
                UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
            Inner = new UAssetAPI.FieldTypes.FObjectProperty
            {
                SerializedType = new FName(asset, "ObjectProperty"),
                Name = new FName(asset, name),
                Flags = EObjectFlags.RF_Public,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 8,
                PropertyFlags = instanced
                    ? EPropertyFlags.CPF_InstancedReference
                    : EPropertyFlags.CPF_None,
                RepNotifyFunc = new FName(asset, "None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                PropertyClass = innerClass,
            },
        };
    }
    UAssetAPI.FieldTypes.FObjectProperty ObjectLocal(string name,
        FPackageIndex klass)
    {
        return new UAssetAPI.FieldTypes.FObjectProperty
        {
            SerializedType = new FName(asset, "ObjectProperty"),
            Name = new FName(asset, name),
            Flags = EObjectFlags.RF_Public,
            ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
            ElementSize = 8,
            PropertyFlags = EPropertyFlags.CPF_None,
            RepNotifyFunc = new FName(asset, "None"),
            BlueprintReplicationCondition =
                UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
            PropertyClass = klass,
        };
    }
    FunctionExport WriteFunction(string fnName, EFunctionFlags flags,
        int superRef, UAssetAPI.FieldTypes.FProperty[] props,
        UAssetAPI.Kismet.Bytecode.KismetExpression[] steps, int totalSize)
    {
        var existing = asset.Exports.OfType<FunctionExport>()
            .FirstOrDefault(e => e.ObjectName.ToString() == fnName);
        var fe = existing ?? new FunctionExport(classExport);
        fe.ObjectName = new FName(asset, fnName);
        fe.OuterIndex = new FPackageIndex(classIndex);
        fe.ClassIndex = functionClass;
        fe.TemplateIndex = defaultFunction;
        fe.SuperStruct = new FPackageIndex(superRef);
        fe.SuperIndex = new FPackageIndex(superRef);
        fe.FunctionFlags = flags;
        fe.Data ??= new List<PropertyData>();
        fe.Field ??= new UAssetAPI.FieldTypes.UField
        {
            Next = new FPackageIndex(0),
        };
        fe.Children ??= Array.Empty<FPackageIndex>();
        fe.LoadedProperties = props;
        fe.ScriptBytecode = steps;
        fe.ScriptBytecodeSize = totalSize;
        fe.ObjectFlags = EObjectFlags.RF_Public;
        fe.Extras = new byte[FunctionTailSize];
        fe.CreateBeforeSerializationDependencies.Clear();
        fe.SerializationBeforeSerializationDependencies.Clear();
        foreach (var value in props.OfType<UAssetAPI.FieldTypes.FObjectProperty>())
            AddPreloadDep(fe.CreateBeforeSerializationDependencies,
                value.PropertyClass);
        foreach (var value in props.OfType<UAssetAPI.FieldTypes.FArrayProperty>())
            if (value.Inner is UAssetAPI.FieldTypes.FObjectProperty inner)
                AddPreloadDep(fe.CreateBeforeSerializationDependencies,
                    inner.PropertyClass);
        AddPreloadDep(fe.SerializationBeforeSerializationDependencies,
            new FPackageIndex(superRef));
        var mentioned = new SortedSet<int>();
        foreach (var expression in steps)
            CollectImports(expression, mentioned);
        foreach (int index in mentioned.Reverse())
            AddPreloadDep(
                asset.Imports[-index - 1].ClassName.ToString() == "ScriptStruct"
                    ? fe.SerializationBeforeSerializationDependencies
                    : fe.CreateBeforeSerializationDependencies,
                new FPackageIndex(index));
        AddPreloadDep(fe.CreateBeforeCreateDependencies,
            new FPackageIndex(classIndex));
        AddPreloadDep(fe.CreateBeforeCreateDependencies,
            new FPackageIndex(superRef));
        int fnIndex = existing != null
            ? asset.Exports.IndexOf(existing) + 1
            : asset.Exports.Count + 1;
        if (existing == null)
            asset.Exports.Add(fe);
        var fnKey = new FName(asset, fnName);
        classExport.FuncMap ??= new TMap<FName, FPackageIndex>();
        classExport.FuncMap[fnKey] = new FPackageIndex(fnIndex);
        classExport.Children ??= Array.Empty<FPackageIndex>();
        if (classExport.Children.All(c => c.Index != fnIndex))
            classExport.Children = classExport.Children
                .Append(new FPackageIndex(fnIndex)).ToArray();
        AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
            new FPackageIndex(fnIndex));
        return fe;
    }

    // ---- UserConstructionScript: build the subslot tree ---------------
    var ucsExisting = asset.Exports.OfType<FunctionExport>()
        .FirstOrDefault(e => e.ObjectName.ToString()
            == "UserConstructionScript");
    int ucsIndex = ucsExisting != null
        ? asset.Exports.IndexOf(ucsExisting) + 1 : asset.Exports.Count + 1;
    int makeSubslotFn = EnsureFunctionImport("/Script/Astro", "Subslot",
        "MakeSubslot");
    var ucsProps = new List<UAssetAPI.FieldTypes.FProperty>();
    var ucsBody = new List<UAssetAPI.Kismet.Bytecode.KismetExpression>();
    int arraySeq = 0;
    int objectSeq = 0;
    UAssetAPI.Kismet.Bytecode.KismetExpression LocalRead(string name)
        => new UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalVariable
        {
            Variable = Ptr(ucsIndex, name),
        };
    // "Subslot 1_2" is stored as "Subslot 1" plus a number, so the name has
    // to be the class's own one. A new name that only reads the same is a
    // different one to the game.
    KismetPropertyPointer ComponentPtr(string name)
    {
        var known = classExport.LoadedProperties
            .FirstOrDefault(p => p.Name.ToString() == name);
        return known == null ? Ptr(classIndex, name)
            : new KismetPropertyPointer(new FFieldPath(
                new[] { known.Name }, new FPackageIndex(classIndex),
                asset.Exports.Count + 2));
    }
    string BuildSubslot(System.Text.Json.JsonElement nodeEl)
    {
        var subLocals = new List<string>();
        if (nodeEl.TryGetProperty("subs", out var subsEl)
            && subsEl.ValueKind == System.Text.Json.JsonValueKind.Array
            && subsEl.GetArrayLength() > 0)
        {
            foreach (var childEl in subsEl.EnumerateArray())
                subLocals.Add(BuildSubslot(childEl));
        }
        string compArray = "AOYArray" + arraySeq++;
        string subArray = "AOYArray" + arraySeq++;
        string resultLocal = "AOYSub" + objectSeq++;
        ucsProps.Add(ArrayLocal(compArray, sceneClass, true));
        ucsProps.Add(ArrayLocal(subArray, subslotClass, false));
        ucsProps.Add(ObjectLocal(resultLocal, subslotClass));
        var slotValues =
            new List<UAssetAPI.Kismet.Bytecode.KismetExpression>();
        if (nodeEl.TryGetProperty("slots", out var slotsEl)
            && slotsEl.ValueKind == System.Text.Json.JsonValueKind.Array)
        {
            foreach (var slotEl in slotsEl.EnumerateArray())
            {
                string? comp = slotEl.ValueKind
                    == System.Text.Json.JsonValueKind.String
                    ? slotEl.GetString() : null;
                if (!string.IsNullOrEmpty(comp))
                    slotValues.Add(
                        new UAssetAPI.Kismet.Bytecode.Expressions
                            .EX_InstanceVariable
                        {
                            Variable = ComponentPtr(comp),
                        });
                else
                    slotValues.Add(
                        new UAssetAPI.Kismet.Bytecode.Expressions
                            .EX_NoObject());
            }
        }
        var subValues =
            new List<UAssetAPI.Kismet.Bytecode.KismetExpression>();
        foreach (var child in subLocals)
            subValues.Add(LocalRead(child));
        ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_SetArray
        {
            AssigningProperty = LocalRead(compArray),
            Elements = slotValues.ToArray(),
        });
        ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_SetArray
        {
            AssigningProperty = LocalRead(subArray),
            Elements = subValues.ToArray(),
        });
        ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetObj
        {
            VariableExpression = LocalRead(resultLocal),
            AssignmentExpression =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_CallMath
                {
                    StackNode = new FPackageIndex(makeSubslotFn),
                    Parameters = new UAssetAPI.Kismet.Bytecode
                        .KismetExpression[]
                    {
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_Self(),
                        LocalRead(compArray),
                        LocalRead(subArray),
                    },
                },
        });
        return resultLocal;
    }
    int ucsSize = 0;
    if (treeEl.ValueKind == System.Text.Json.JsonValueKind.Object)
    {
    string rootLocal = BuildSubslot(treeEl);
    ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetObj
    {
        VariableExpression =
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_InstanceVariable
            {
                Variable = Ptr(classIndex, "SubSlot"),
            },
        AssignmentExpression = LocalRead(rootLocal),
    });
    ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_Return
    {
        ReturnExpression =
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_Nothing(),
    });
    ucsBody.Add(new UAssetAPI.Kismet.Bytecode.Expressions.EX_EndOfScript());
    ucsSize = ucsBody.Sum(step => SizeOf(asset, step));
    int ucsSuper = EnsureFunctionImport("/Script/Engine", "Actor",
        "UserConstructionScript");
    WriteFunction("UserConstructionScript",
        EFunctionFlags.FUNC_Event | EFunctionFlags.FUNC_Public
        | EFunctionFlags.FUNC_HasDefaults
        | EFunctionFlags.FUNC_BlueprintCallable
        | EFunctionFlags.FUNC_BlueprintEvent,
        ucsSuper, ucsProps.ToArray(), ucsBody.ToArray(), ucsSize);
    }

    // The slot's own tier (one above the biggest spot) and how many tiers
    // it covers, exactly like the game's chassis slots.
    var cdo = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
        e.ObjectName.ToString().StartsWith("Default__",
            StringComparison.Ordinal)
        && e.ObjectName.ToString().EndsWith("_C", StringComparison.Ordinal));
    if (cdo != null && !gameSlot)
    {
        cdo.Data ??= new List<PropertyData>();
        void SetInt(string propName, int value)
        {
            var known = cdo.Data.OfType<IntPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == propName);
            if (known != null) known.Value = value;
            else cdo.Data.Add(new IntPropertyData(
                new FName(asset, propName)) { Value = value });
        }
        SetInt("SlotTier", slotTier);
        SetInt("SlotTierCount", 1);
    }

    // ---- AcceptsItem: only the item sizes with at least one spot -------
    bool madeAccepts = false;
    if (allowedEl.HasValue || refusedTiers.Count > 0)
    {
        var acceptExisting = asset.Exports.OfType<FunctionExport>()
            .FirstOrDefault(e => e.ObjectName.ToString() == "AcceptsItem");
        int acceptIndex = acceptExisting != null
            ? asset.Exports.IndexOf(acceptExisting) + 1
            : asset.Exports.Count + 1;
        var tiers = new List<int>();
        if (allowedEl?.ValueKind
            == System.Text.Json.JsonValueKind.Array)
            foreach (var item in allowedEl.Value.EnumerateArray())
                if (item.TryGetInt32(out int allowedTier))
                    tiers.Add(allowedTier);
        UAssetAPI.Kismet.Bytecode.KismetExpression acceptExpr;
        if (gameSlot)
        {
            UAssetAPI.Kismet.Bytecode.KismetExpression TheItem()
                => new UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalVariable
                    { Variable = Ptr(acceptIndex, "Item") };
            // What the game itself says, and then not one of these sizes.
            acceptExpr = new UAssetAPI.Kismet.Bytecode.Expressions
                .EX_FinalFunction
            {
                StackNode = new FPackageIndex(EnsureFunctionImport(
                    "/Script/Astro", "ItemSlot", "AcceptsItem")),
                Parameters = new[] { TheItem() },
            };
            var sizePointer = OwnerPtr("/Script/Astro/PhysicalItem", "Class",
                "ToolMoveTier");
            foreach (int refusedTier in refusedTiers)
            {
                var size = new UAssetAPI.Kismet.Bytecode.Expressions
                    .EX_InstanceVariable { Variable = sizePointer };
                acceptExpr = MathCall("BooleanAND", acceptExpr,
                    MathCall("NotEqual_IntInt",
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                        {
                            ObjectExpression = TheItem(),
                            Offset = (uint)SizeOf(asset, size),
                            RValuePointer = sizePointer,
                            ContextExpression = size,
                        }, IntConst(refusedTier)));
            }
        }
        else if (tiers.Count == 0)
        {
            acceptExpr =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_False();
        }
        else
        {
            var itemLocal =
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalVariable
                {
                    Variable = Ptr(acceptIndex, "Item"),
                };
            var notNull = MathCall("NotEqual_ObjectObject", itemLocal,
                new UAssetAPI.Kismet.Bytecode.Expressions.EX_NoObject());
            var tierPointer = OwnerPtr("/Script/Astro/PhysicalItem", "Class",
                "ToolMoveTier");
            UAssetAPI.Kismet.Bytecode.KismetExpression TierRead()
                => ItemRead(tierPointer);
            UAssetAPI.Kismet.Bytecode.KismetExpression ItemRead(
                KismetPropertyPointer pointer)
                => OnItem(new UAssetAPI.Kismet.Bytecode.Expressions
                    .EX_InstanceVariable { Variable = pointer }, pointer);
            UAssetAPI.Kismet.Bytecode.KismetExpression HasTag(string tag)
            {
                asset.AddNameReference(new FString(tag));
                int function = EnsureFunctionImport("/Script/Engine", "Actor",
                    "ActorHasTag");
                return OnItem(new UAssetAPI.Kismet.Bytecode.Expressions
                    .EX_FinalFunction
                {
                    StackNode = new FPackageIndex(function),
                    Parameters = new UAssetAPI.Kismet.Bytecode
                        .KismetExpression[]
                    {
                        new UAssetAPI.Kismet.Bytecode.Expressions.EX_NameConst
                            { Value = new FName(asset, tag) },
                    },
                }, Ptr(function, "ReturnValue"));
            }
            UAssetAPI.Kismet.Bytecode.KismetExpression OnItem(
                UAssetAPI.Kismet.Bytecode.KismetExpression read,
                KismetPropertyPointer result)
            {
                return new UAssetAPI.Kismet.Bytecode.Expressions.EX_Context
                {
                    ObjectExpression = new UAssetAPI.Kismet.Bytecode
                        .Expressions.EX_LocalVariable
                    {
                        Variable = Ptr(acceptIndex, "Item"),
                    },
                    Offset = (uint)SizeOf(asset, read),
                    RValuePointer = result,
                    ContextExpression = read,
                };
            }
            UAssetAPI.Kismet.Bytecode.KismetExpression? wanted = null;
            foreach (int allowedTier in tiers)
            {
                var same = MathCall("EqualEqual_IntInt", TierRead(),
                    IntConst(allowedTier));
                wanted = wanted == null ? same
                    : MathCall("BooleanOR", wanted, same);
            }
            // An item without a size takes the whole slot, whatever sizes the
            // slot has spots for.
            if (spec.TryGetProperty("own_tag", out var wholeEl)
                && wholeEl.GetString() is string wholeTag
                && wholeTag.Length > 0)
                wanted = MathCall("BooleanOR", wanted!, HasTag(wholeTag));
            acceptExpr = MathCall("BooleanAND", notNull, wanted!);
            // An item that was told not to fit this slot carries its mark.
            if (spec.TryGetProperty("blocked_tag", out var tagEl)
                && tagEl.GetString() is string blockedTag
                && blockedTag.Length > 0)
            {
                acceptExpr = MathCall("BooleanAND", acceptExpr,
                    MathCall("Not_PreBool", HasTag(blockedTag)));
            }
            // An item without a size can't go in the game's slots, but it can
            // go in this one. The game's own items like that still can't.
            if (spec.TryGetProperty("own_tag", out var ownEl)
                && ownEl.GetString() is string ownTag && ownTag.Length > 0)
            {
                acceptExpr = MathCall("BooleanAND", acceptExpr,
                    MathCall("BooleanOR",
                        MathCall("Not_PreBool", ItemRead(OwnerPtr(
                            "/Script/Astro/PhysicalItem", "Class",
                            "IsUnslottable"))),
                        HasTag(ownTag)));
                asset.AddNameReference(
                    new FString("CanAcceptUnslottableItems"));
                if (cdo != null && cdo.Data.All(p => p.Name.ToString()
                        != "CanAcceptUnslottableItems"))
                    cdo.Data.Add(new BoolPropertyData(new FName(asset,
                        "CanAcceptUnslottableItems")) { Value = true });
            }
        }
        var returnOut =
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_LocalOutVariable
            {
                Variable = Ptr(acceptIndex, "ReturnValue"),
            };
        var acceptBody = new UAssetAPI.Kismet.Bytecode.KismetExpression[]
        {
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_LetBool
            {
                VariableExpression = returnOut,
                AssignmentExpression = acceptExpr,
            },
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_Return
            {
                ReturnExpression =
                    new UAssetAPI.Kismet.Bytecode.Expressions
                        .EX_LocalOutVariable
                    {
                        Variable = Ptr(acceptIndex, "ReturnValue"),
                    },
            },
            new UAssetAPI.Kismet.Bytecode.Expressions.EX_EndOfScript(),
        };
        int acceptSize = acceptBody.Sum(step => SizeOf(asset, step));
        var acceptProps = new UAssetAPI.FieldTypes.FProperty[]
        {
            new UAssetAPI.FieldTypes.FObjectProperty
            {
                SerializedType = new FName(asset, "ObjectProperty"),
                Name = new FName(asset, "Item"),
                Flags = EObjectFlags.RF_Public,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 8,
                PropertyFlags = EPropertyFlags.CPF_Parm
                    | EPropertyFlags.CPF_BlueprintVisible
                    | EPropertyFlags.CPF_BlueprintReadOnly,
                RepNotifyFunc = new FName(asset, "None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                PropertyClass = physicalClass,
            },
            new UAssetAPI.FieldTypes.FBoolProperty
            {
                SerializedType = new FName(asset, "BoolProperty"),
                Name = new FName(asset, "ReturnValue"),
                Flags = EObjectFlags.RF_Public,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 1,
                PropertyFlags = EPropertyFlags.CPF_Parm
                    | EPropertyFlags.CPF_OutParm
                    | EPropertyFlags.CPF_ReturnParm,
                RepNotifyFunc = new FName(asset, "None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                FieldSize = 1,
                ByteOffset = 0,
                ByteMask = 1,
                FieldMask = 255,
                NativeBool = true,
                Value = false,
            },
        };
        int acceptSuper = EnsureFunctionImport("/Script/Astro", "ItemSlot",
            "AcceptsItem");
        WriteFunction("AcceptsItem",
            EFunctionFlags.FUNC_Event | EFunctionFlags.FUNC_Public
            | EFunctionFlags.FUNC_HasOutParms
            | EFunctionFlags.FUNC_BlueprintCallable
            | EFunctionFlags.FUNC_BlueprintEvent,
            acceptSuper, acceptProps, acceptBody, acceptSize);
        madeAccepts = true;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, slot_tier = slotTier, ucs_bytes = ucsSize,
        accepts_item = madeAccepts, exports = asset.Exports.Count,
    }));
    return 0;
}

// How big a cooked model is: its middle and half size.
if (command == "mesh-bounds")
{
    var bounds = asset.Exports.OfType<NormalExport>().SelectMany(e => e.Data)
        .OfType<StructPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == "ExtendedBounds");
    if (bounds == null)
    {
        Console.Error.WriteLine("This model doesn't say how big it is.");
        return 4;
    }
    float[] Measure(string name)
    {
        // A vector that is all zero can be left out of the file.
        var at = bounds.Value.OfType<StructPropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == name)
            ?.Value.OfType<VectorPropertyData>().FirstOrDefault()?.Value;
        return at is FVector v
            ? new[] { (float)v.X, (float)v.Y, (float)v.Z } : new float[3];
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        origin = Measure("Origin"), extent = Measure("BoxExtent"),
    }));
    return 0;
}

// Points everything in a file that uses one asset at another one like it.
if (command == "rename-refs")
{
    if (args.Length < 4)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade rename-refs <file.uasset> <OldName> <NewName> [NewFolder/]");
        return 2;
    }
    var names = asset.GetNameMapIndexList();
    int renamed = 0;
    for (int i = 0; i < names.Count; i++)
    {
        string was = names[i].Value;
        string leaf = was[(was.LastIndexOf('/') + 1)..];
        string now = leaf == args[2] ? args[3]
            : leaf == args[2] + "_C" ? args[3] + "_C"
            : leaf == $"Default__{args[2]}_C" ? $"Default__{args[3]}_C" : leaf;
        if (now == leaf) continue;
        string folder = was[..(was.Length - leaf.Length)];
        // Given a folder, it also moves there.
        asset.SetNameReference(i, new FString(
            (folder != "" && args.Length > 4 ? args[4] : folder) + now));
        renamed++;
    }
    SaveAsset(asset, path);
    Console.WriteLine($"{{\"renamed\":{renamed}}}");
    return renamed > 0 ? 0 : 4;
}

// Lets an item's cable plugs carry power: tells the game to make a power node
// for the item and to tie it to the item's ActorStreamingPowerNode component.
if (command == "bp-add-power-node")
{
    var link = asset.Exports.OfType<NormalExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == "EntityLinkComponent");
    if (link == null)
    {
        Console.Error.WriteLine("The item can't be linked to a power node.");
        return 4;
    }
    FName Named(string name)
    {
        asset.AddNameReference(new FString(name));
        return new FName(asset, name);
    }
    foreach (var name in new[] { "ArrayProperty", "StructProperty",
                                 "NameProperty", "ObjectProperty" })
        Named(name);
    var node = EnsureAssetImport(asset,
        "/Script/Astro/StreamingPowerNodeComponentContainer", "Class",
        "/Script/CoreUObject");
    link.Data ??= new List<PropertyData>();
    link.Data.RemoveAll(p => p.Name.ToString() == "EntityDefinition");
    link.Data.Add(new StructPropertyData(Named("EntityDefinition"),
        Named("AstroEntityDefinition"))
    {
        Value = new List<PropertyData>
        {
            new ArrayPropertyData(Named("Components"))
            {
                ArrayType = Named("StructProperty"),
                Value = new PropertyData[]
                {
                    new StructPropertyData(Named("Components"),
                        Named("NamedEntityComponentDefinition"))
                    {
                        Value = new List<PropertyData>
                        {
                            new NamePropertyData(Named("Name"))
                            {
                                Value = Named("StreamingPowerNode"),
                            },
                            new ObjectPropertyData(Named("ComponentType"))
                            {
                                Value = node,
                            },
                            new NamePropertyData(
                                Named("LinkedActorComponentName"))
                            {
                                Value = Named("ActorStreamingPowerNode"),
                            },
                            new ArrayPropertyData(
                                Named("ComponentSubobjectDefinitions"))
                            {
                                ArrayType = Named("ObjectProperty"),
                                Value = Array.Empty<PropertyData>(),
                            },
                        },
                    },
                },
            },
        },
    });
    AddPreloadDep(link.CreateBeforeSerializationDependencies, node);
    SaveAsset(asset, path);
    Console.WriteLine("{}");
    return 0;
}

// Replaces an item's USE prompt. The tooltip's other texts and its picture are
// copied from the item type next to the blueprint, because an override hides
// everything the tooltip normally shows.
if (command == "bp-set-prompt")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade bp-set-prompt <item_BP.uasset> <prompt.json>");
        return 2;
    }
    using var promptDoc = System.Text.Json.JsonDocument.Parse(
        File.ReadAllText(args[2]));
    // Without a text only the badge changes, and the game's prompts stay.
    bool hasPrompt = promptDoc.RootElement.TryGetProperty("text", out var textEl);
    string promptText = hasPrompt ? textEl.GetString() ?? "" : "";
    string promptAction = hasPrompt
        ? promptDoc.RootElement.GetProperty("action").GetString() ?? "" : "";
    var tooltip = asset.Exports.OfType<NormalExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == "TooltipComponent");
    if (tooltip == null)
    {
        Console.Error.WriteLine("The item has no tooltip to change.");
        return 4;
    }
    string typePath = System.Text.RegularExpressions.Regex.Replace(
        path, "_BP\\.uasset$", "_IT.uasset");
    var typeAsset = new UAsset(typePath, EngineVersion.VER_UE4_27);
    var typeData = typeAsset.Exports.OfType<NormalExport>()
        .First(e => e.ObjectName.ToString().StartsWith("Default__",
            StringComparison.Ordinal)).Data;

    FName Named(string name)
    {
        asset.AddNameReference(new FString(name));
        return new FName(asset, name);
    }
    PropertyData Text(string name, string value)
    {
        var prop = new TextPropertyData(Named(name));
        SetTextLiteral(prop, value);
        return prop;
    }
    PropertyData CopiedText(string name, string from)
        => Text(name, typeData.OfType<TextPropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == from)
            ?.CultureInvariantString?.Value ?? "");
    PropertyData Choice(string name, string type, string value)
        => new EnumPropertyData(Named(name))
        {
            EnumType = Named(type), Value = Named(type + "::" + value),
        };
    StructPropertyData Struct(string name, string type,
                              params PropertyData[] values)
        => new(Named(name), Named(type)) { Value = values.ToList() };

    // Everything the tooltip shows, with its own words on the prompt.
    PropertyData[] Display(string words, NormalExport owner)
    {
        var shown = new List<PropertyData>();
        if (hasPrompt)
            shown.Add(new ArrayPropertyData(Named("InteractionPrompts"))
            {
                ArrayType = Named("StructProperty"),
                Value = new PropertyData[]
                {
                    Struct("InteractionPrompts", "InteractionPromptEntryData",
                        new NamePropertyData(Named("ActionName"))
                        {
                            Value = Named(promptAction),
                        },
                        Text("DisplayName", words),
                        Choice("InteractionType", "EInputKeyInteractionType",
                            "Press")),
                },
            });
        shown.Add(CopiedText("Description", "Description"));
        shown.Add(CopiedText("Title", "Name"));
        shown.Add(CopiedText("SubTitle", "TooltipSubtitle"));
        if (promptDoc.RootElement.TryGetProperty("color", out var tint))
        {
            var part = tint.EnumerateArray().Select(v => v.GetSingle()).ToArray();
            shown.Add(Struct("BadgeColor", "LinearColor",
                new LinearColorPropertyData(Named("BadgeColor"))
                {
                    Value = new FLinearColor(part[0], part[1], part[2], part[3]),
                }));
        }
        if (promptDoc.RootElement.TryGetProperty("background", out var back)
            && !string.IsNullOrEmpty(back.GetString()))
        {
            var behind = EnsureAssetImport(asset, back.GetString()!,
                "Texture2D", "/Script/Engine");
            shown.Add(new ObjectPropertyData(
                Named("ResourceObjectBadgeBackground")) { Value = behind });
            AddPreloadDep(owner.CreateBeforeSerializationDependencies, behind);
        }
        var iconRef = typeData.OfType<ObjectPropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == "WidgetIcon")?.Value;
        if (iconRef != null && iconRef.IsImport())
        {
            var icon = iconRef.ToImport(typeAsset);
            var iconPackage = icon.OuterIndex.ToImport(typeAsset);
            var iconHere = EnsureAssetImport(asset,
                iconPackage.ObjectName + "/" + icon.ObjectName,
                icon.ClassName.ToString(), icon.ClassPackage.ToString());
            shown.Add(new ObjectPropertyData(Named("ResourceObjectBadge"))
            {
                Value = iconHere,
            });
            AddPreloadDep(owner.CreateBeforeSerializationDependencies, iconHere);
        }
        return shown.ToArray();
    }
    tooltip.Data ??= new List<PropertyData>();
    tooltip.Data.RemoveAll(p => p.Name.ToString() == "WidgetOverrideStack");
    tooltip.Data.Add(new ArrayPropertyData(Named("WidgetOverrideStack"))
    {
        ArrayType = Named("StructProperty"),
        Value = new PropertyData[]
        {
            Struct("WidgetOverrideStack", "TooltipWidgetOverride",
                new NamePropertyData(Named("Name")) { Value = Named("AOY_Prompt") },
                Choice("VisibilityControlOverride", "ETooltipVisibilityControl",
                    "ShowOnFocus"),
                new BoolPropertyData(Named("bOverrideUseAndExaminePrompts"))
                {
                    Value = hasPrompt,
                },
                Struct("ProximityVisibilityDataOverride",
                    "TooltipProximityBadgeVisibilityData",
                    new FloatPropertyData(Named("BadgeProximityRadius"))
                    {
                        Value = 1000f,
                    },
                    new FloatPropertyData(Named("DetailsProximityRadius"))
                    {
                        Value = 500f,
                    }),
                Struct("DisplayDataOverride", "TooltipWidgetDisplayData",
                    Display(promptText, tooltip))),
        },
    });
    // Prompts to switch between while playing are kept on the item itself.
    if (promptDoc.RootElement.TryGetProperty("choices", out var choices))
    {
        var itemClass = asset.Exports.OfType<ClassExport>()
            .First(e => e.ObjectName.ToString().EndsWith("_C"));
        var itemDefaults = asset.Exports.OfType<NormalExport>()
            .First(e => e.ObjectName.ToString().StartsWith("Default__",
                StringComparison.Ordinal));
        var displayStruct = EnsureAssetImport(asset,
            "/Script/Astro/TooltipWidgetDisplayData", "ScriptStruct",
            "/Script/CoreUObject");
        AddPreloadDep(itemClass.SerializationBeforeSerializationDependencies,
            displayStruct);
        var kept = (itemClass.LoadedProperties
                ?? Array.Empty<UAssetAPI.FieldTypes.FProperty>())
            .Where(p => !p.Name.ToString().StartsWith("AOYPrompt")).ToList();
        itemDefaults.Data.RemoveAll(
            p => p.Name.ToString().StartsWith("AOYPrompt"));
        int number = 0;
        foreach (var choice in choices.EnumerateArray())
        {
            string name = "AOYPrompt" + number++;
            kept.Add(new UAssetAPI.FieldTypes.FStructProperty
            {
                SerializedType = Named("StructProperty"),
                Name = Named(name),
                Flags = EObjectFlags.RF_Public | EObjectFlags.RF_LoadCompleted,
                ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
                ElementSize = 136,
                PropertyFlags = EPropertyFlags.CPF_Edit
                    | EPropertyFlags.CPF_BlueprintVisible,
                RepNotifyFunc = Named("None"),
                BlueprintReplicationCondition =
                    UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
                Struct = displayStruct,
            });
            itemDefaults.Data.Add(Struct(name, "TooltipWidgetDisplayData",
                Display(choice.GetString() ?? "", itemDefaults)));
        }
        itemClass.LoadedProperties = kept.ToArray();
    }
    foreach (var name in new[]
             {
                 "ArrayProperty", "StructProperty", "NameProperty",
                 "EnumProperty", "BoolProperty", "FloatProperty",
                 "TextProperty", "ObjectProperty", "ByteProperty",
             })
        asset.AddNameReference(new FString(name));
    SaveAsset(asset, path);
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, prompt = promptText,
    }));
    return 0;
}

if (command == "bp-bind-signal")
{
    if (args.Length < 5)
    {
        Console.Error.WriteLine("Usage: AOYTrade bp-bind-signal <file.uasset> "
            + "<ComponentExport> <PropName> <FunctionName> [OwnerExport]");
        return 2;
    }
    string componentName = args[2];
    string propertyName = args[3];
    string fnName = args[4];
    var component = asset.Exports.OfType<NormalExport>()
        .FirstOrDefault(e => e.ObjectName.ToString() == componentName);
    if (component == null)
    {
        Console.Error.WriteLine($"No normal export named {componentName}.");
        return 4;
    }
    int componentIndex = asset.Exports.IndexOf(component) + 1;
    var classExport = asset.Exports.OfType<ClassExport>()
        .FirstOrDefault(e => e.ObjectName.ToString().EndsWith("_C"));
    if (classExport == null)
    {
        Console.Error.WriteLine("No Blueprint class export found.");
        return 4;
    }
    int classIndex = asset.Exports.IndexOf(classExport) + 1;
    var cdo = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
        e.ObjectName.ToString().StartsWith("Default__", StringComparison.Ordinal)
        && e.ObjectName.ToString().EndsWith("_C", StringComparison.Ordinal));
    // Older builds wrote the delegate straight onto the component template,
    // where it points at the CDO instead of the spawned actor. Drop that.
    component.Data ??= new List<PropertyData>();
    component.Data.RemoveAll(p => p.Name.ToString() == propertyName
        && p is MulticastInlineDelegatePropertyData);
    string componentPropertyName = "";
    if (cdo?.Data != null)
    {
        foreach (var prop in cdo.Data.OfType<ObjectPropertyData>())
        {
            if (prop.Value.Index == componentIndex)
            {
                componentPropertyName = prop.Name.ToString();
                break;
            }
        }
    }
    if (componentPropertyName.Length == 0)
        componentPropertyName = componentName;

    // UBlueprintGeneratedClass::BindDynamicDelegates runs a
    // UComponentDelegateBinding when the actor is built; that is how the
    // Blueprint compiler binds component events to actor functions.
    var bindingClass = EnsureAssetImport(asset,
        "/Script/Engine/ComponentDelegateBinding", "Class",
        "/Script/CoreUObject");
    var defaultBinding = EnsureDefaultObjectImport(asset,
        "Default__ComponentDelegateBinding", "ComponentDelegateBinding",
        "/Script/Engine", "/Script/Engine");
    var bindingExport = asset.Exports.OfType<NormalExport>().FirstOrDefault(e =>
        e.ObjectName.ToString().StartsWith("ComponentDelegateBinding",
            StringComparison.Ordinal));
    if (bindingExport == null)
    {
        string bindingName = "ComponentDelegateBinding_0";
        int suffix = 0;
        while (asset.Exports.Any(e => e.ObjectName.ToString() == bindingName))
            bindingName = "ComponentDelegateBinding_" + (++suffix);
        bindingExport = new NormalExport(asset, Array.Empty<byte>())
        {
            ObjectName = new FName(asset, bindingName),
            OuterIndex = new FPackageIndex(classIndex),
            ClassIndex = bindingClass,
            SuperIndex = new FPackageIndex(0),
            TemplateIndex = defaultBinding,
            ObjectFlags = EObjectFlags.RF_NoFlags,
            Data = new List<PropertyData>(),
        };
        asset.Exports.Add(bindingExport);
        asset.AddNameReference(new FString(bindingName));
        AddPreloadDep(bindingExport.SerializationBeforeCreateDependencies,
            bindingClass);
        AddPreloadDep(bindingExport.SerializationBeforeCreateDependencies,
            defaultBinding);
        AddPreloadDep(bindingExport.CreateBeforeCreateDependencies,
            new FPackageIndex(classIndex));
    }
    int bindingIndex = asset.Exports.IndexOf(bindingExport) + 1;
    foreach (var nm in new[]
             {
                 "ComponentDelegateBindings", "BlueprintComponentDelegateBinding",
                 "ComponentPropertyName", "DelegatePropertyName",
                 "FunctionNameToBind", componentPropertyName, propertyName,
                 fnName, "DynamicBindingObjects",
                 // Property type tags the serializer writes by name.
                 "ArrayProperty", "StructProperty", "ObjectProperty",
                 "NameProperty", "BoolProperty", "ByteProperty",
                 "FloatProperty", "IntProperty",
             })
    {
        asset.AddNameReference(new FString(nm));
    }
    bindingExport.Data ??= new List<PropertyData>();
    var bindingsArray = bindingExport.Data.OfType<ArrayPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == "ComponentDelegateBindings");
    if (bindingsArray == null)
    {
        bindingsArray = new ArrayPropertyData(
            new FName(asset, "ComponentDelegateBindings"))
        {
            ArrayType = new FName(asset, "StructProperty"),
            Value = Array.Empty<PropertyData>(),
        };
        bindingExport.Data.Add(bindingsArray);
    }
    var kept = bindingsArray.Value.OfType<StructPropertyData>().Where(s =>
    {
        var comp = s.Value.OfType<NamePropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == "ComponentPropertyName");
        var del = s.Value.OfType<NamePropertyData>()
            .FirstOrDefault(p => p.Name.ToString() == "DelegatePropertyName");
        return !(comp?.Value.ToString() == componentPropertyName
                 && del?.Value.ToString() == propertyName);
    }).Cast<PropertyData>();
    var bindingStruct = new StructPropertyData(
        new FName(asset, "ComponentDelegateBindings"),
        new FName(asset, "BlueprintComponentDelegateBinding"))
    {
        Value = new List<PropertyData>
        {
            new NamePropertyData(new FName(asset, "ComponentPropertyName"))
            {
                Value = new FName(asset, componentPropertyName),
            },
            new NamePropertyData(new FName(asset, "DelegatePropertyName"))
            {
                Value = new FName(asset, propertyName),
            },
            new NamePropertyData(new FName(asset, "FunctionNameToBind"))
            {
                Value = new FName(asset, fnName),
            },
        },
    };
    bindingsArray.Value = kept.Append(bindingStruct).ToArray();
    classExport.Data ??= new List<PropertyData>();
    var dynamicBindings = classExport.Data.OfType<ArrayPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == "DynamicBindingObjects");
    if (dynamicBindings == null)
    {
        dynamicBindings = new ArrayPropertyData(
            new FName(asset, "DynamicBindingObjects"))
        {
            ArrayType = new FName(asset, "ObjectProperty"),
            Value = Array.Empty<PropertyData>(),
        };
        classExport.Data.Add(dynamicBindings);
    }
    if (!dynamicBindings.Value.OfType<ObjectPropertyData>()
            .Any(p => p.Value.Index == bindingIndex))
    {
        dynamicBindings.Value = dynamicBindings.Value
            .Append(new ObjectPropertyData(new FName(asset, "None"))
            {
                Value = new FPackageIndex(bindingIndex),
            })
            .ToArray();
    }
    AddPreloadDep(classExport.CreateBeforeSerializationDependencies,
        new FPackageIndex(bindingIndex));
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, component = componentName,
        component_property = componentPropertyName, prop = propertyName,
        function = fnName, binding = bindingIndex,
    }));
    return 0;
}

if (command == "array-remove-ref")
{
    if (args.Length < 5)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade array-remove-ref <file.uasset> <ExportName.Prop> "
            + "<object_path> <class_package> <class_name>");
        return 2;
    }
    var rmSteps = ParsePath(args[2]);
    if (rmSteps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    if (Navigate(asset, rmSteps, out string? rmError) is not ArrayPropertyData rmArr)
    {
        Console.Error.WriteLine(rmError ?? $"No such array property: {args[2]}");
        return 4;
    }
    var keep = new List<PropertyData>();
    int removedCount = 0;
    string wantPath = args[3];
    if (wantPath.EndsWith("_C", StringComparison.Ordinal))
        wantPath = wantPath[..^2];
    foreach (var element in rmArr.Value)
    {
        if (element is ObjectPropertyData obj)
        {
            string elementPath = ImportObjectPath(asset, obj.Value.Index);
            if (elementPath == wantPath)
            {
                removedCount++;
                continue;
            }
        }
        keep.Add(element);
    }
    if (removedCount == 0)
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path, removed = false, count = rmArr.Value.Length,
        }));
        return 0;
    }
    rmArr.Value = keep.ToArray();
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, removed = true, count = rmArr.Value.Length,
    }));
    return 0;
}

if (command == "mesh-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine("Usage: AOYTrade mesh-set <file.uasset> <mesh_object_path>");
        return 2;
    }
    string meshPath = args[2];
    if (meshPath.Length == 0)
    {
        Console.Error.WriteLine("Mesh object path cannot be empty.");
        return 2;
    }
    int meshCount = 0;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is ObjectPropertyData o && prop.Name.ToString() == "StaticMesh")
            {
                o.Value = EnsureAssetImport(
                    asset, meshPath, "StaticMesh", "/Script/Engine");
                meshCount++;
            }
        }
    }
    if (meshCount == 0)
    {
        Console.Error.WriteLine("No StaticMesh properties found in this actor.");
        return 4;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, mesh = meshPath, meshes = meshCount,
    }));
    return 0;
}

if (command == "mesh-materials")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade mesh-materials <mesh.uasset> <material_object_path>");
        return 2;
    }
    string materialPath = args[2].Trim();
    if (materialPath.Length == 0)
    {
        Console.Error.WriteLine("Material object path cannot be empty.");
        return 2;
    }
    int slots = 0;
    int filled = 0;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is not ArrayPropertyData arr
                || prop.Name.ToString() != "StaticMaterials")
                continue;
            foreach (var item in arr.Value)
            {
                if (item is not StructPropertyData st) continue;
                slots++;
                var mat = st.Value
                    .OfType<ObjectPropertyData>()
                    .FirstOrDefault(p => p.Name.ToString() == "MaterialInterface");
                if (mat == null || (mat.Value != null && mat.Value.Index != 0))
                    continue;
                mat ??= new ObjectPropertyData(new FName(asset, "MaterialInterface"));
                mat.Value = EnsureAssetImport(
                    asset, materialPath, "Material", "/Script/Engine");
                if (!st.Value.Contains(mat))
                    st.Value.Add(mat);
                filled++;
            }
        }
    }
    if (slots == 0)
    {
        Console.Error.WriteLine("No StaticMaterials found in this mesh.");
        return 4;
    }
    if (filled == 0)
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path, material = materialPath, slots, filled,
        }));
        return 0;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, material = materialPath, slots, filled,
    }));
    return 0;
}

if (command == "mesh-material-set")
{
    if (args.Length < 3)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade mesh-material-set <mesh.uasset> <material_object_path>");
        return 2;
    }
    string materialPath = args[2].Trim();
    if (materialPath.Length == 0)
    {
        Console.Error.WriteLine("Material object path cannot be empty.");
        return 2;
    }
    int slots = 0;
    foreach (var exp in asset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop is not ArrayPropertyData arr
                || prop.Name.ToString() != "StaticMaterials")
                continue;
            foreach (var item in arr.Value)
            {
                if (item is not StructPropertyData st) continue;
                slots++;
                var mat = st.Value
                    .OfType<ObjectPropertyData>()
                    .FirstOrDefault(p => p.Name.ToString() == "MaterialInterface");
                if (mat == null)
                {
                    mat = new ObjectPropertyData(
                        new FName(asset, "MaterialInterface"));
                    st.Value.Add(mat);
                }
                mat.Value = EnsureAssetImport(
                    asset, materialPath, "Material", "/Script/Engine");
            }
        }
    }
    if (slots == 0)
    {
        Console.Error.WriteLine("No StaticMaterials found in this mesh.");
        return 4;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, material = materialPath, slots,
    }));
    return 0;
}

if (command == "item-link")
{
    if (args.Length < 5)
    {
        Console.Error.WriteLine(
            "Usage: AOYTrade item-link <item.uasset> <actor.uasset> "
            + "<item_class_path> <actor_class_path>");
        return 2;
    }
    string actorPath = Path.GetFullPath(args[2]);
    string itemClassPath = args[3];
    string actorClassPath = args[4];
    UAsset actorAsset;
    try
    {
        actorAsset = new UAsset(actorPath, EngineVersion.VER_UE4_27);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Actor load failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    var itemCdo = FindItemPropertiesExport(asset);
    if (itemCdo?.Data == null)
    {
        Console.Error.WriteLine("No item properties export found in the item asset.");
        return 4;
    }
    var pickupProp = FindItemProp(itemCdo, "PickupActor") as ObjectPropertyData;
    if (pickupProp == null)
    {
        pickupProp = new ObjectPropertyData(new FName(asset, "PickupActor"));
        itemCdo.Data.Add(pickupProp);
    }
    pickupProp.Value = EnsureAssetImport(
        asset, actorClassPath, "BlueprintGeneratedClass", "/Script/Engine");

    bool linkedItemType = false;
    foreach (var export in actorAsset.Exports.OfType<NormalExport>())
    {
        if (export.Data == null) continue;
        var itemTypeProp = FindItemProp(export, "ItemType") as ObjectPropertyData;
        if (itemTypeProp == null) continue;
        itemTypeProp.Value = EnsureAssetImport(
            actorAsset, itemClassPath, "BlueprintGeneratedClass", "/Script/Engine");
        linkedItemType = true;
    }
    if (!linkedItemType)
    {
        Console.Error.WriteLine(
            "The actor has no ItemType property; printing may not create the "
            + "custom item.");
    }
    try
    {
        SaveAsset(asset, path);
        SaveAsset(actorAsset, actorPath);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path, actor = actorPath, linked_item_type = linkedItemType,
    }));
    return 0;
}

if (command is "get" or "set")
{
    if (args.Length < 3 || (command == "set" && args.Length < 4))
    {
        Console.Error.WriteLine($"Usage: AOYTrade {command} <file.uasset> <ExportName.Prop[key]...> [json-value]");
        return 2;
    }
    var steps = ParsePath(args[2]);
    if (steps == null)
    {
        Console.Error.WriteLine($"Bad property path: {args[2]}");
        return 2;
    }
    var target = Navigate(asset, steps, out string? navError);
    if (target is not PropertyData leaf)
    {
        Console.Error.WriteLine(navError ?? $"No such property: {args[2]}");
        return 4;
    }
    if (command == "get")
    {
        Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
        {
            file = path,
            path = args[2],
            node = DumpProp(leaf, 0),
        }));
        return 0;
    }
    object? newVal;
    try
    {
        using var doc = System.Text.Json.JsonDocument.Parse(args[3]);
        var el = doc.RootElement;
        newVal = el.ValueKind switch
        {
            System.Text.Json.JsonValueKind.Number => el.TryGetInt32(out int iv) ? (object)iv : el.GetDouble(),
            System.Text.Json.JsonValueKind.True => true,
            System.Text.Json.JsonValueKind.False => false,
            _ => null,
        };
    }
    catch (System.Text.Json.JsonException)
    {
        newVal = null;
    }
    bool isFloat = leaf is FloatPropertyData;
    bool isInt = leaf is IntPropertyData;
    bool isBool = leaf is BoolPropertyData;
    bool isByte = leaf is BytePropertyData;
    if (!isFloat && !isInt && !isBool && !isByte)
    {
        Console.Error.WriteLine($"Cannot set values of type {leaf.GetType().Name}; only float, int, byte and bool leaves are supported.");
        return 4;
    }
    if (newVal == null)
    {
        Console.Error.WriteLine("Value must be a JSON number or boolean.");
        return 4;
    }
    try
    {
        if (leaf is FloatPropertyData fp) fp.Value = Convert.ToSingle(newVal, System.Globalization.CultureInfo.InvariantCulture);
        else if (leaf is IntPropertyData ip) ip.Value = Convert.ToInt32(newVal, System.Globalization.CultureInfo.InvariantCulture);
        else if (leaf is BytePropertyData byp) byp.Value = Convert.ToByte(newVal, System.Globalization.CultureInfo.InvariantCulture);
        else ((BoolPropertyData)leaf).Value = Convert.ToBoolean(newVal, System.Globalization.CultureInfo.InvariantCulture);
    }
    catch (Exception ex) when (ex is FormatException || ex is InvalidCastException || ex is OverflowException)
    {
        Console.Error.WriteLine($"Value does not fit {leaf.GetType().Name}.");
        return 4;
    }
    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new { file = path, path = args[2] }));
    return 0;
}

if (command is "set-value" or "set-values")
{
    var triplets = new List<(int sec, int item, float val)>();
    if (command == "set-value")
    {
        if (args.Length < 5 || !int.TryParse(args[2], out int s) || !int.TryParse(args[3], out int i)
            || !float.TryParse(args[4], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float v))
        {
            Console.Error.WriteLine($"Usage: AOYTrade set-value <file.uasset> <section_ref> <item_ref> <value>");
            return 2;
        }
        triplets.Add((s, i, v));
    }
    else
    {
        if ((args.Length - 2) % 3 != 0 || args.Length < 5)
        {
            Console.Error.WriteLine($"Usage: AOYTrade set-values <file.uasset> [<section_ref> <item_ref> <value>]...");
            return 2;
        }
        for (int a = 2; a < args.Length; a += 3)
        {
            if (!int.TryParse(args[a], out int s) || !int.TryParse(args[a + 1], out int i)
                || !float.TryParse(args[a + 2], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out float v))
            {
                Console.Error.WriteLine($"Bad triplet starting at argument {a + 1}.");
                return 2;
            }
            triplets.Add((s, i, v));
        }
    }
    foreach (var (s, i, v) in triplets)
    {
        if (v is < 0 or > 1000000)
        {
            Console.Error.WriteLine($"Bad trade value: {v}");
            return 4;
        }
    }

    var tradeMap = FindTradeMap(asset);
    if (tradeMap == null)
    {
        Console.Error.WriteLine("No trade map found in this asset.");
        return 4;
    }
    foreach (var (s, i, v) in triplets)
    {
        bool found = false;
        foreach (var kv in tradeMap.Value)
        {
            if (kv.Key is not ObjectPropertyData ok || ok.Value.Index != s)
                continue;
            var inner = InnerRows(kv.Value);
            if (inner == null)
                continue;
            foreach (var row in inner.Value)
            {
                if (row.Key is ObjectPropertyData rok && rok.Value.Index == i && row.Value is FloatPropertyData f)
                {
                    f.Value = v;
                    found = true;
                    break;
                }
            }
            break;
        }
        if (!found)
        {
            Console.Error.WriteLine($"Item {i} is not in section {s}.");
            return 4;
        }
    }

    try
    {
        SaveAsset(asset, path);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine($"Save failed: {ex.GetType().Name}: {ex.Message}");
        return 1;
    }
    Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(new
    {
        file = path,
        command,
        applied = triplets.Count,
    }));
    return 0;
}

NormalExport? FindItemPropertiesExport(UAsset itemAsset)
{
    // The item's display fields live on its class default object.
    foreach (var exp in itemAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data != null
            && exp.ObjectName.ToString().StartsWith("Default__",
                StringComparison.Ordinal))
            return exp;
    }
    // Some item-like assets have no CDO; fall back to the first export that
    // carries an editable display field.
    foreach (var exp in itemAsset.Exports.OfType<NormalExport>())
    {
        if (exp.Data == null) continue;
        foreach (var prop in exp.Data)
        {
            if (prop.Name.ToString() is "Name" or "Description" or "WidgetIcon"
                or "UseSquareIconBackground")
                return exp;
        }
    }
    return null;
}

NormalExport? FindItemCatalogExport(UAsset itemAsset)
{
    foreach (var exp in itemAsset.Exports.OfType<NormalExport>())
    {
        if (exp.ObjectName.ToString().StartsWith("ItemCatalogData",
                StringComparison.Ordinal))
            return exp;
    }
    return null;
}

PropertyData? FindItemProp(NormalExport exp, string name)
    => exp.Data?.FirstOrDefault(p => p.Name.ToString() == name);

(TextPropertyData? name, TextPropertyData? description) FindItemTextProps(
    UAsset itemAsset)
{
    TextPropertyData? nameProp = null;
    TextPropertyData? descriptionProp = null;
    var export = FindItemPropertiesExport(itemAsset);
    if (export?.Data != null)
    {
        foreach (var prop in export.Data)
        {
            if (prop is not TextPropertyData tp) continue;
            string propName = prop.Name.ToString();
            if (propName == "Name" && nameProp == null)
                nameProp = tp;
            else if (descriptionProp == null
                     && propName.Contains("Description", StringComparison.Ordinal))
                descriptionProp = tp;
        }
    }
    return (nameProp, descriptionProp);
}

FStringTable? LoadStringTable(string tablePath, string contentRoot,
                              Dictionary<string, FStringTable?> tableCache)
{
    string packagePath = tablePath;
    int dot = packagePath.LastIndexOf('.');
    if (dot > 0) packagePath = packagePath[..dot];
    var parts = packagePath.Split('/', StringSplitOptions.RemoveEmptyEntries).ToList();
    if (parts.Count < 2 || parts[0] != "Game") return null;
    string tableFile = Path.Combine(contentRoot,
        string.Join('/', parts.Skip(1)) + ".uasset");
    if (!tableCache.TryGetValue(tableFile, out var table))
    {
        table = null;
        try
        {
            var tableAsset = new UAsset(tableFile, EngineVersion.VER_UE4_27);
            foreach (var export in tableAsset.Exports)
            {
                if (export is StringTableExport ste)
                {
                    table = ste.Table;
                    break;
                }
            }
        }
        catch
        {
            table = null;
        }
        tableCache[tableFile] = table;
    }
    return table;
}

string LoadStringTableValue(string tablePath, string key, string contentRoot,
                            Dictionary<string, FStringTable?> tableCache)
{
    if (tablePath.Length == 0 || key.Length == 0) return "";
    var table = LoadStringTable(tablePath, contentRoot, tableCache);
    if (table == null) return "";
    try
    {
        foreach (var kv in table)
        {
            if (kv.Key is null) continue;
            if (kv.Key.ToString() == key)
                return kv.Value?.ToString() ?? "";
        }
    }
    catch
    {
        return "";
    }
    return "";
}

string ResolveTextProperty(TextPropertyData tp, string contentRoot,
                           Dictionary<string, FStringTable?> tableCache)
{
    string key = tp.Value?.ToString() ?? "";
    if (tp.HistoryType == TextHistoryType.Base
        || tp.HistoryType == TextHistoryType.None)
        return tp.CultureInvariantString?.ToString() ?? key;
    if (tp.HistoryType == TextHistoryType.RawText)
        return key;
    if (tp.HistoryType != TextHistoryType.StringTableEntry)
        return key;
    string tablePath = tp.TableId?.ToString() ?? "";
    string value = LoadStringTableValue(tablePath, key, contentRoot, tableCache);
    if (value.Length == 0)
        value = tp.CultureInvariantString?.ToString() ?? "";
    return value;
}

(string name, string description) ResolveItemTexts(
    UAsset itemAsset, string contentRoot,
    Dictionary<string, FStringTable?> tableCache)
{
    try
    {
        var (nameProp, descriptionProp) = FindItemTextProps(itemAsset);
        string name = nameProp != null
            ? ResolveTextProperty(nameProp, contentRoot, tableCache) : "";
        string description = descriptionProp != null
            ? ResolveTextProperty(descriptionProp, contentRoot, tableCache) : "";

        // Some item types (for example the crafted Fault Finder) have no
        // Name property. Their Description still points into a string table;
        // derive the matching *_Name key from it.
        if (name.Length == 0 && descriptionProp != null
            && descriptionProp.HistoryType == TextHistoryType.StringTableEntry)
        {
            string tablePath = descriptionProp.TableId?.ToString() ?? "";
            string key = descriptionProp.Value?.ToString() ?? "";
            if (tablePath.Length > 0 && key.Length > 0)
            {
                string stem = key;
                foreach (var suffix in new[] { "_Description", "_Desc",
                                               "_Tooltip", "_Subtitle" })
                {
                    if (stem.EndsWith(suffix, StringComparison.Ordinal))
                    {
                        stem = stem[..^suffix.Length];
                        break;
                    }
                }
                var candidates = new List<string> { stem + "_Name" };
                string reduced = stem;
                foreach (var qualifier in new[] { "CraftedFull", "FullCrafted",
                                                  "Crafted", "Full", "Base",
                                                  "Active", "Default", "Any",
                                                  "Type1", "Type2", "Type3" })
                {
                    if (!reduced.Contains(qualifier, StringComparison.Ordinal))
                        continue;
                    reduced = reduced.Replace(qualifier, "",
                        StringComparison.Ordinal);
                    candidates.Add(reduced + "_Name");
                }
                foreach (var candidate in candidates)
                {
                    string value = LoadStringTableValue(
                        tablePath, candidate, contentRoot, tableCache);
                    if (value.Length > 0)
                    {
                        name = value;
                        break;
                    }
                }
            }
        }

        return (name, description);
    }
    catch
    {
        return ("", "");
    }
}

string ResolveDisplayName(UAsset itemAsset, string contentRoot,
                          Dictionary<string, FStringTable?> tableCache)
    => ResolveItemTexts(itemAsset, contentRoot, tableCache).name;

// Unreal reads one-byte strings as plain ASCII, so anything else must be stored
// as UTF-16.
static FString StoredText(string text)
    => new(text, text.All(char.IsAscii)
        ? System.Text.Encoding.ASCII : System.Text.Encoding.Unicode);

string SetTextLiteral(TextPropertyData prop, string text)
{
    prop.HistoryType = TextHistoryType.None;
    prop.Value = null;
    prop.CultureInvariantString = StoredText(text);
    return text;
}

(string path, string name) ResolveObjectRef(UAsset itemAsset, int objectRef)
{
    if (objectRef >= 0) return ("", "");
    return (ImportObjectPath(itemAsset, objectRef),
            ImportName(itemAsset, objectRef));
}

FPackageIndex EnsureAssetImport(UAsset target, string objectPath,
                                string className, string classPackage)
{
    var bits = objectPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
    if (bits.Length < 2)
        throw new ArgumentException(
            "Object path must include at least a package and object name.");
    string objectName = bits[^1];
    // Package is everything before the object name. Canonical object paths
    // repeat the name (Package/Name/Name), so after this slice the package
    // still ends with the asset name.
    string packagePath = "/" + string.Join('/', bits[..^1]);

    FPackageIndex EnsurePackage(string pkg)
    {
        for (int i = 0; i < target.Imports.Count; i++)
        {
            var imp = target.Imports[i];
            if (imp.ClassName?.ToString() == "Package"
                && imp.ObjectName.ToString() == pkg)
                return new FPackageIndex(-i - 1);
        }
        return target.AddImport(new Import("/Script/CoreUObject", "Package",
            new FPackageIndex(0), pkg, false, target));
    }

    var packageRef = EnsurePackage(packagePath);
    for (int i = 0; i < target.Imports.Count; i++)
    {
        var imp = target.Imports[i];
        if (imp.ObjectName.ToString() == objectName
            && imp.ClassName?.ToString() == className
            && imp.OuterIndex.Index == packageRef.Index)
            return new FPackageIndex(-i - 1);
    }
    return target.AddImport(new Import(classPackage, className,
        packageRef, objectName, false, target));
}

FPackageIndex EnsureBlueprintClassImport(UAsset target, string packageOrObject)
{
    string text = (packageOrObject ?? "").Trim().Replace('\\', '/');
    string objectName;
    string packagePath;
    int dot = text.LastIndexOf('.');
    if (dot > 0)
    {
        objectName = text[(dot + 1)..];
        packagePath = text[..dot];
    }
    else
    {
        var bits = text.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (bits.Length < 2)
            throw new ArgumentException(
                "Class path must include a package and an asset name.");
        objectName = bits[^1];
        packagePath = bits[^1] == bits[^2]
            ? "/" + string.Join('/', bits[..^1])
            : "/" + string.Join('/', bits);
    }
    if (!objectName.EndsWith("_C", StringComparison.Ordinal))
        objectName += "_C";
    return EnsureAssetImport(target, packagePath + "/" + objectName,
        "BlueprintGeneratedClass", "/Script/Engine");
}

FPackageIndex EnsureDefaultObjectImport(UAsset target, string objectName,
                                        string className, string classPackage,
                                        string packagePath)
{
    FPackageIndex packageRef = new FPackageIndex(0);
    for (int i = 0; i < target.Imports.Count; i++)
    {
        var imp = target.Imports[i];
        if (imp.ClassName?.ToString() == "Package"
            && imp.ObjectName.ToString() == packagePath)
        {
            packageRef = new FPackageIndex(-i - 1);
            break;
        }
    }
    if (packageRef.Index == 0)
    {
        packageRef = target.AddImport(new Import("/Script/CoreUObject", "Package",
            new FPackageIndex(0), packagePath, false, target));
    }
    for (int i = 0; i < target.Imports.Count; i++)
    {
        var imp = target.Imports[i];
        if (imp.ObjectName.ToString() == objectName
            && imp.ClassName?.ToString() == className
            && imp.OuterIndex.Index == packageRef.Index)
            return new FPackageIndex(-i - 1);
    }
    return target.AddImport(new Import(classPackage, className, packageRef,
        objectName, false, target));
}

// Finds every import a piece of bytecode refers to.
void CollectImports(object? node, SortedSet<int> found)
{
    switch (node)
    {
        case null or string:
            return;
        case FPackageIndex index:
            if (index.Index < 0) found.Add(index.Index);
            return;
        case FFieldPath path:
            CollectImports(path.ResolvedOwner, found);
            return;
        case System.Collections.IEnumerable many:
            foreach (var item in many) CollectImports(item, found);
            return;
    }
    var type = node.GetType();
    if (!type.IsClass
        || type.Namespace?.StartsWith("UAssetAPI.Kismet") != true) return;
    foreach (var field in type.GetFields(
        System.Reflection.BindingFlags.Public
        | System.Reflection.BindingFlags.Instance))
        CollectImports(field.GetValue(node), found);
}

// The game only loads what an export lists before reading it, so anything a
// property points at must be on that list or it can come out empty.
bool LinkUsedImports(UAsset target)
{
    IEnumerable<FPackageIndex> Used(PropertyData? prop) => prop switch
    {
        ObjectPropertyData o when o.Value != null => new[] { o.Value },
        StructPropertyData s => s.Value.SelectMany(Used),
        ArrayPropertyData a => a.Value.SelectMany(Used), // sets as well
        MapPropertyData m => m.Value.SelectMany(
            kv => Used(kv.Key).Concat(Used(kv.Value))),
        _ => Array.Empty<FPackageIndex>(),
    };
    bool changed = false;
    foreach (var export in target.Exports.OfType<NormalExport>())
    {
        if (export.Data == null) continue;
        var listed = export.SerializationBeforeSerializationDependencies
            .Concat(export.CreateBeforeSerializationDependencies)
            .Concat(export.SerializationBeforeCreateDependencies)
            .Concat(export.CreateBeforeCreateDependencies)
            .Select(x => x.Index).ToHashSet();
        foreach (var used in export.Data.SelectMany(Used).ToList())
            if (used.Index < 0 && listed.Add(used.Index))
            {
                export.CreateBeforeSerializationDependencies.Add(used);
                changed = true;
            }
    }
    return changed;
}

void SaveAsset(UAsset target, string file)
{
    LinkUsedImports(target);
    target.Write(file);
}

void AddPreloadDep(List<FPackageIndex> list, FPackageIndex dep)
{
    if (dep == null || dep.Index == 0) return;
    if (list.All(x => x.Index != dep.Index))
        list.Add(dep);
}

void WireComponentExport(Export template, FPackageIndex componentClass,
                         FPackageIndex defaultObject, int classIndex,
                         FPackageIndex[] extraCreateDeps)
{
    template.TemplateIndex = defaultObject;
    AddPreloadDep(template.SerializationBeforeSerializationDependencies,
        new FPackageIndex(classIndex));
    AddPreloadDep(template.SerializationBeforeCreateDependencies, componentClass);
    AddPreloadDep(template.SerializationBeforeCreateDependencies, defaultObject);
    foreach (var extra in extraCreateDeps)
        AddPreloadDep(template.CreateBeforeSerializationDependencies, extra);
    AddPreloadDep(template.CreateBeforeCreateDependencies, new FPackageIndex(classIndex));
}

// UBlueprintGeneratedClass::GetDefaultObjectPreloadDependencies: added
// components have to be loaded before the item's defaults are.
void WireDefaults(UAsset target, int nodeIndex, int templateIndex)
{
    var defaults = target.Exports.First(e => e.ObjectName.ToString()
        .StartsWith("Default__", StringComparison.Ordinal));
    foreach (int index in new[] { nodeIndex, templateIndex })
        AddPreloadDep(defaults.SerializationBeforeSerializationDependencies,
            new FPackageIndex(index));
}

void WireScsNodeExport(Export node, FPackageIndex templateRef,
                       FPackageIndex componentClass, FPackageIndex scsNodeClass,
                       FPackageIndex defaultScsNode, int scsIndex)
{
    node.TemplateIndex = defaultScsNode;
    AddPreloadDep(node.CreateBeforeSerializationDependencies, templateRef);
    AddPreloadDep(node.CreateBeforeSerializationDependencies, componentClass);
    AddPreloadDep(node.SerializationBeforeCreateDependencies, scsNodeClass);
    AddPreloadDep(node.SerializationBeforeCreateDependencies, defaultScsNode);
    AddPreloadDep(node.CreateBeforeCreateDependencies, new FPackageIndex(scsIndex));
}

PropertyData? MakeComponentProp(UAsset target,
                                System.Text.Json.JsonElement prop,
                                List<FPackageIndex> needed)
{
    FName Named(string text)
    {
        target.AddNameReference(new FString(text));
        return new FName(target, text);
    }
    FPackageIndex Asset(string objectPath, string className)
    {
        var found = EnsureAssetImport(target, objectPath, className,
            "/Script/Engine");
        needed.Add(found);
        return found;
    }
    if (prop.ValueKind != System.Text.Json.JsonValueKind.Object)
        return null;
    string name = prop.TryGetProperty("name", out var nameEl)
        ? nameEl.GetString() ?? "" : "";
    string kind = prop.TryGetProperty("type", out var kindEl)
        ? kindEl.GetString() ?? "bool" : "bool";
    if (name.Length == 0 || !prop.TryGetProperty("value", out var value))
        return null;
    switch (kind)
    {
        case "bool":
            return new BoolPropertyData(new FName(target, name))
            {
                Value = value.GetBoolean(),
            };
        case "int":
            return new IntPropertyData(new FName(target, name))
            {
                Value = value.GetInt32(),
            };
        case "float":
            return new FloatPropertyData(new FName(target, name))
            {
                Value = (float)value.GetDouble(),
            };
        case "name":
            return new NamePropertyData(new FName(target, name))
            {
                Value = new FName(target, value.GetString() ?? ""),
            };
        case "object":
            return new ObjectPropertyData(Named(name))
            {
                Value = Asset(value.GetString() ?? "",
                    prop.GetProperty("class").GetString() ?? ""),
            };
        case "vector":
            Named("Vector");
            Named(name);
            return MakeVectorStruct(target, name, value[0].GetDouble(),
                value[1].GetDouble(), value[2].GetDouble());
        // One material on every part of a model.
        case "materials":
        {
            var model = new UAsset(prop.GetProperty("mesh_file").GetString(),
                EngineVersion.VER_UE4_27);
            int parts = Math.Max(1, model.Exports.OfType<NormalExport>()
                .SelectMany(e => e.Data).OfType<ArrayPropertyData>()
                .FirstOrDefault(p => p.Name.ToString() == "StaticMaterials")
                ?.Value.Length ?? 1);
            var material = Asset(value.GetString() ?? "", "Material");
            return new ArrayPropertyData(Named(name))
            {
                ArrayType = Named("ObjectProperty"),
                Value = Enumerable.Range(0, parts).Select(i =>
                    (PropertyData)new ObjectPropertyData(Named(i.ToString()))
                    {
                        Value = material,
                    }).ToArray(),
            };
        }
        // Only there to be looked at, set up the way the game does it.
        case "no_collision":
        {
            BytePropertyData Choice(string field, string type, string choice)
                => new(Named(field))
                {
                    ByteType = BytePropertyType.FName, EnumType = Named(type),
                    EnumValue = Named(choice),
                };
            Named("ByteProperty");
            return new StructPropertyData(Named(name), Named("BodyInstance"))
            {
                Value = new List<PropertyData>
                {
                    Choice("ObjectType", "ECollisionChannel", "ECC_WorldStatic"),
                    Choice("CollisionEnabled", "ECollisionEnabled",
                        "ECollisionEnabled::NoCollision"),
                    new NamePropertyData(Named("CollisionProfileName"))
                    {
                        Value = Named("NoCollision"),
                    },
                },
            };
        }
        default:
            return null;
    }
}

UAssetAPI.FieldTypes.FObjectProperty MakeObjectVariable(UAsset target,
    string name, FPackageIndex type, EPropertyFlags flags)
{
    foreach (var used in new[] { "ObjectProperty", "None", name })
        target.AddNameReference(new FString(used));
    return new UAssetAPI.FieldTypes.FObjectProperty
    {
        SerializedType = new FName(target, "ObjectProperty"),
        Name = new FName(target, name),
        Flags = EObjectFlags.RF_Public | EObjectFlags.RF_LoadCompleted,
        ArrayDim = UAssetAPI.FieldTypes.EArrayDim.TArray,
        ElementSize = 8,
        PropertyFlags = flags,
        RepNotifyFunc = new FName(target, "None"),
        BlueprintReplicationCondition =
            UAssetAPI.FieldTypes.ELifetimeCondition.COND_None,
        PropertyClass = type,
    };
}

StructPropertyData MakeVectorStruct(UAsset target, string name,
                                    double x, double y, double z)
{
    var prop = new StructPropertyData(new FName(target, name),
        new FName(target, "Vector"));
    prop.Value.Add(new VectorPropertyData(new FName(target, name))
    {
        Value = new FVector((float)x, (float)y, (float)z),
    });
    return prop;
}

StructPropertyData MakeRotatorStruct(UAsset target, string name,
                                     double pitch, double yaw, double roll)
{
    var prop = new StructPropertyData(new FName(target, name),
        new FName(target, "Rotator"));
    prop.Value.Add(new RotatorPropertyData(new FName(target, name))
    {
        Value = new FRotator((float)pitch, (float)yaw, (float)roll),
    });
    return prop;
}

StructPropertyData MakeGuidStruct(UAsset target, string name, Guid value)
{
    var prop = new StructPropertyData(new FName(target, name),
        new FName(target, "Guid"));
    prop.Value.Add(new GuidPropertyData(new FName(target, name))
    {
        Value = value,
    });
    return prop;
}

ArrayPropertyData GetOrAddObjectArray(UAsset target, NormalExport owner,
                                      string name)
{
    var existing = owner.Data?.OfType<ArrayPropertyData>()
        .FirstOrDefault(p => p.Name.ToString() == name);
    if (existing != null) return existing;
    var array = new ArrayPropertyData(new FName(target, name))
    {
        ArrayType = new FName(target, "ObjectProperty"),
        Value = Array.Empty<PropertyData>(),
    };
    owner.Data ??= new List<PropertyData>();
    owner.Data.Add(array);
    return array;
}

double[] ReadTriple(System.Text.Json.JsonElement obj, string key,
                    double[] fallback)
{
    if (!obj.TryGetProperty(key, out var el)
        || el.ValueKind != System.Text.Json.JsonValueKind.Array)
        return fallback;
    var values = new List<double>();
    foreach (var item in el.EnumerateArray())
    {
        if (item.ValueKind == System.Text.Json.JsonValueKind.Number
            && item.TryGetDouble(out double d))
            values.Add(d);
    }
    while (values.Count < 3) values.Add(0.0);
    return new[] { values[0], values[1], values[2] };
}

string FlatProp(PropertyData prop) => prop switch
{
    FloatPropertyData f => f.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),
    IntPropertyData i => i.Value.ToString(),
    NamePropertyData n => n.Value.ToString(),
    ObjectPropertyData o => o.Value.ToString(),
    BytePropertyData by => by.Value.ToString(),
    BoolPropertyData b => b.Value.ToString(),
    EnumPropertyData e => e.Value.ToString(),
    TextPropertyData t => TextOf(t),
    VectorPropertyData v => $"{v.Value.X},{v.Value.Y},{v.Value.Z}",
    RotatorPropertyData r => $"{r.Value.Pitch},{r.Value.Yaw},{r.Value.Roll}",
    GuidPropertyData g => g.Value.ToString(),
    _ => prop.GetType().Name,
};

string TextOf(TextPropertyData t)
{
    string source = t.CultureInvariantString?.ToString() ?? "";
    if (!string.IsNullOrEmpty(source) && source != "None")
        return source;
    string value = t.Value?.ToString() ?? "";
    string table = t.TableId?.ToString() ?? "";
    if (t.HistoryType == TextHistoryType.StringTableEntry)
        return $"StringTableEntry:{table}:{value}";
    if (t.HistoryType == TextHistoryType.Base)
        return $"Base:{t.Namespace}:{value}:{source}";
    return value == "None" ? "" : value;
}

object DumpProp(PropertyData prop, int depth)
{
    string typeName = prop.GetType().Name;
    string name = prop.Name.ToString();
    if (depth > 3) return new { name, type = typeName };
    return prop switch
    {
        MapPropertyData m => new
        {
            name,
            type = typeName,
            entries = m.Value.Select(kv => new
            {
                key = DumpProp(kv.Key, depth + 1),
                value = DumpProp(kv.Value, depth + 1),
            }).ToList(),
        },
        StructPropertyData s => new
        {
            name,
            type = typeName,
            struct_type = s.StructType?.ToString() ?? "",
            fields = s.Value.Select(p => DumpProp(p, depth + 1)).ToList(),
        },
        ArrayPropertyData a => new
        {
            name,
            type = typeName,
            array_type = a.ArrayType?.ToString() ?? "",
            items = ((System.Collections.IEnumerable)a.Value).Cast<PropertyData>().Select(p => DumpProp(p, depth + 1)).ToList(),
        },
        _ => new { name, type = typeName, value = FlatProp(prop) },
    };
}

Console.Error.WriteLine($"Unknown command: {command}");
return 2;

MapPropertyData? FindMapNamed(UAsset asset, string name)
{
    foreach (var exp in asset.Exports)
    {
        if (exp is not NormalExport ne || ne.Data == null) continue;
        foreach (var prop in ne.Data)
            if (prop is MapPropertyData m && m.Name.ToString() == name)
                return m;
    }
    return null;
}

MapPropertyData? FindTradeMap(UAsset asset)
{
    foreach (var exp in asset.Exports)
    {
        if (exp is NormalExport ne && ne.Data != null)
        {
            foreach (var prop in ne.Data)
            {
                if (prop is MapPropertyData m && m.Value.Count > 0)
                    return m;
            }
        }
    }
    return null;
}

MapPropertyData? InnerRows(PropertyData sectionValue)
{
    if (sectionValue is StructPropertyData s)
    {
        foreach (var prop in s.Value)
        {
            if (prop is MapPropertyData m)
                return m;
        }
    }
    return null;
}

string ImportName(UAsset asset, int importRef)
{
    int idx = -importRef - 1;
    if (0 <= idx && idx < asset.Imports.Count)
    {
        string name = asset.Imports[idx].ObjectName.ToString();
        if (name.EndsWith("_C"))
            name = name[..^2];
        return name;
    }
    return "";
}

string ImportObjectPath(UAsset asset, int importRef)
{
    int idx = -importRef - 1;
    if (0 > idx || idx >= asset.Imports.Count)
        return "";
    var imp = asset.Imports[idx];
    var outer = imp.OuterIndex;
    string prefix = "";
    if (outer != null && outer.Index < 0)
    {
        string p = ImportObjectPath(asset, outer.Index);
        if (p.Length > 0)
            prefix = p + "/";
    }
    string name = imp.ObjectName.ToString();
    if (name.EndsWith("_C"))
        name = name[..^2];
    // Strip the lead package name (e.g. /Game) is already part of outer; return full.
    return prefix + name;
}

string PackagePath(string objPath)
{
    // Mod references use the package path (e.g. /Game/A/B), not the object path
    // the import chain yields (e.g. /Game/A/B/B). Drop a trailing duplicate.
    var parts = objPath.Split('/', StringSplitOptions.RemoveEmptyEntries).ToList();
    if (parts.Count >= 2 && parts[^1] == parts[^2])
        parts.RemoveAt(parts.Count - 1);
    return parts.Count > 0 ? "/" + string.Join('/', parts) : objPath;
}

string ImportPackagePath(UAsset asset, int importRef)
{
    // Canonical package path: the nearest Package import's name. This avoids the
    // doubled object segment ImportObjectPath can produce (e.g. .../Repackager/Repackager).
    int idx = -importRef - 1;
    if (0 > idx || idx >= asset.Imports.Count)
        return "";
    var imp = asset.Imports[idx];
    if (imp.ClassName?.ToString() == "Package")
        return imp.ObjectName.ToString();
    var outer = imp.OuterIndex;
    int guard = 0;
    while (outer != null && outer.Index < 0 && guard++ < 64)
    {
        int oi = -outer.Index - 1;
        if (oi < 0 || oi >= asset.Imports.Count)
            break;
        var oimp = asset.Imports[oi];
        if (oimp.ClassName?.ToString() == "Package")
            return oimp.ObjectName.ToString();
        outer = oimp.OuterIndex;
    }
    return PackagePath(ImportObjectPath(asset, importRef));
}

string? FindContentRoot(string assetPath)
{
    var dir = new DirectoryInfo(Path.GetDirectoryName(Path.GetFullPath(assetPath)) ?? "");
    while (dir != null)
    {
        if (dir.Name.Equals("Content", StringComparison.OrdinalIgnoreCase))
            return dir.FullName;
        dir = dir.Parent;
    }
    return null;
}

List<(string name, string? key)>? ParsePath(string spec)
{
    var steps = new List<(string name, string? key)>();
    foreach (var part in spec.Split('.', StringSplitOptions.RemoveEmptyEntries))
    {
        // Property names may contain spaces or other characters (for example
        // "Tether Distance" and "Power Battery_GEN_VARIABLE").
        var m = System.Text.RegularExpressions.Regex.Match(part, @"^([^\[\].]+)(?:\[(-?\d+|'[^']+')\])?$");
        if (!m.Success)
            return null;
        string? key = m.Groups[2].Success ? m.Groups[2].Value.Trim('\'') : null;
        steps.Add((m.Groups[1].Value, key));
    }
    return steps.Count > 0 ? steps : null;
}

object? Navigate(UAsset asset, List<(string name, string? key)> steps, out string? error)
{
    error = null;
    Export? exp = null;
    foreach (var e in asset.Exports)
    {
        if (e.ObjectName.ToString() == steps[0].name) { exp = e; break; }
    }
    if (exp == null) { error = $"No such export: {steps[0].name}"; return null; }
    object current = exp;
    for (int si = 1; si < steps.Count; si++)
    {
        var (name, key) = steps[si];
        PropertyData? child = null;
        if (current is NormalExport ne && ne.Data != null)
        {
            foreach (var p in ne.Data)
                if (p.Name.ToString() == name) { child = p; break; }
        }
        else if (current is StructPropertyData st)
        {
            foreach (var p in st.Value)
                if (p.Name.ToString() == name) { child = p; break; }
        }
        else { error = $"Cannot step into '{name}': parent is not a struct."; return null; }
        if (child == null) { error = $"No such property: {name}"; return null; }
        current = child;
        if (key != null)
        {
            if (current is MapPropertyData map)
            {
                object? hit = null;
                if (int.TryParse(key, out int n))
                {
                    foreach (var kv in map.Value)
                    {
                        if (kv.Key is ObjectPropertyData ok && ok.Value.Index == n) { hit = kv.Value; break; }
                        if (hit == null && kv.Key is IntPropertyData ip && ip.Value == n) { hit = kv.Value; break; }
                    }
                }
                else
                {
                    foreach (var kv in map.Value)
                    {
                        if (kv.Key is NamePropertyData np && np.Value.ToString() == key) { hit = kv.Value; break; }
                    }
                }
                if (hit == null) { error = $"No such map entry: [{key}]"; return null; }
                current = hit;
            }
            else if (current is ArrayPropertyData arr && int.TryParse(key, out int idx)
                     && idx >= 0 && idx < arr.Value.Length)
            {
                current = arr.Value[idx];
            }
            else { error = $"Cannot index [{key}]: not an array or map."; return null; }
        }
    }
    return current;
}

(KeyValuePair<PropertyData, PropertyData>? row, string? error) FirstRowTemplate(MapPropertyData tradeMap)
{
    foreach (var kv in tradeMap.Value)
    {
        var inner = InnerRows(kv.Value);
        if (inner == null)
            continue;
        foreach (var row in inner.Value)
        {
            if (row.Key is ObjectPropertyData && row.Value is FloatPropertyData)
                return (row, null);
        }
    }
    return (null, "No existing trade row to use as a template.");
}
