#!/usr/bin/env perl
use strict;
use warnings;
use File::Basename qw(dirname);
use File::Temp qw(tempfile);

# The generated ext2 image reserves its first 1024 bytes for boot code. Use
# only the first 64 bytes for the generic mnu boot-module range descriptor;
# append selected configuration, module index and ELF without changing filesystem blocks.
my @selector = $ENV{CEXT_CLI} ? ($ENV{CEXT_CLI}) : ('bash', dirname($0) . '/../../cexts/cext');
my ($operation, $image, $resource_bytes, $executable, $configuration, $extension_stage, $platform_data) = @ARGV;
die "usage: $0 compact <image> 64 <ELF> ... | check <image> <resource-bytes> | pack <image> <resource-bytes> <ELF> [<kernel-config>|-] [<extension-stage>] [<platform-data>|-]\n"
    unless defined($operation) && defined($resource_bytes)
        && $resource_bytes =~ /\A[1-9][0-9]*\z/
        && (($operation eq 'check' && @ARGV == 3)
            || (($operation eq 'pack' || $operation eq 'compact') && @ARGV >= 4 && @ARGV <= 7));

# MNUBMOD v5 permits an empty resource payload. The header is itself
# part of the resource range. Only legacy pack/check need an ext2 source.
my $input;
my $mode = 0644;
if ($operation eq 'compact') {
    die "compact modules require the 64-byte header only\n" unless $resource_bytes == 64;
} else {
    open $input, '<:raw', $image or die "open $image: $!\n";
    my @image_stat = stat($input);
    seek($input, 1024, 0) or die "seek $image: $!\n";
    read($input, my $superblock, 60) == 60 or die "short ext2 superblock: $image\n";
    my $blocks = unpack('V', substr($superblock, 4, 4));
    my $log_block = unpack('V', substr($superblock, 24, 4));
    my $magic = unpack('v', substr($superblock, 56, 2));
    my $matches = $magic == 0xef53 && $log_block <= 6 && $blocks > 0
        && $blocks * (1024 << $log_block) == $resource_bytes
        && $image_stat[7] >= $resource_bytes;
    exit($matches ? 0 : 1) if $operation eq 'check';
    die "ext2 extent does not match resource size: $image\n" unless $matches;
    seek($input, 0, 0) or die "seek $image: $!\n";
    read($input, my $old_header, 64) == 64 or die "short boot header: $image\n";
    die "refusing to replace unknown ext2 boot data: $image\n"
        unless $old_header eq "\0" x 64 || substr($old_header, 0, 8) eq "MNUBMOD\0";
    $mode = $image_stat[2] & 0777;
}

open my $elf, '<:raw', $executable or die "open initial ELF $executable: $!\n";
my $image_bytes = -s $elf;
die "initial ELF must be nonempty and at most 64 MiB: $executable\n"
    unless defined($image_bytes) && $image_bytes >= 16 && $image_bytes <= 64 * 1024 * 1024;
read($elf, my $ident, 16) == 16 or die "short ELF identifier: $executable\n";
die "initial image must be a little-endian ELF64: $executable\n"
    unless substr($ident, 0, 7) eq "\x7fELF\x02\x01\x01";
seek($elf, 0, 0) or die "seek initial ELF: $!\n";

my $configuration_bytes = '';
if (defined($configuration) && $configuration ne '-') {
    open my $options, '<:raw', $configuration or die "open kernel configuration $configuration: $!\n";
    my $length = -s $options;
    die "kernel configuration must be at most 64 KiB: $configuration\n"
        unless defined($length) && $length <= 64 * 1024;
    read($options, $configuration_bytes, $length) == $length
        or die "short kernel configuration: $configuration\n";
    close($options) or die "close kernel configuration: $!\n";
}
my $configuration_length = length($configuration_bytes);
my $module_bytes = '';
if (defined($extension_stage)) {
    open my $modules, '-|', @selector, 'index', $extension_stage
        or die "start boot module selector: $!\n";
    while (1) {
        my $read = read($modules, my $chunk, 1048576);
        die "read selected boot modules: $!\n" unless defined($read);
        last unless $read;
        $module_bytes .= $chunk;
        die "selected native modules exceed 64 MiB\n" if length($module_bytes) > 64 * 1024 * 1024;
    }
    close($modules) or die "native boot module selection failed\n";
}
my $module_length = length($module_bytes);
my $platform_bytes = '';
if (defined($platform_data) && $platform_data ne '-') {
    open my $platform, '<:raw', $platform_data or die "open platform data $platform_data: $!\n";
    my $length = -s $platform;
    die "platform data must be at most 64 KiB: $platform_data\n"
        unless defined($length) && $length <= 64 * 1024;
    read($platform, $platform_bytes, $length) == $length or die "short platform data: $platform_data\n";
    close($platform) or die "close platform data: $!\n";
}
my $platform_length = length($platform_bytes);
# The platform's runtime convention belongs to the image builder. Reuse MIMG
# stack relocations so the kernel copies bytes without knowing auxiliary keys.
# argc=0, argv/env terminators, ELF metadata, AT_NULL, then alignment padding.
my $startup_stack = pack('Q<*', 0, 0, 0, 3, 0, 4, 0, 5, 0, 6, 0, 9, 0, 0, 0, 0);
my $startup_relocations = join('', map { pack('V v v', @$_, 0) }
    ([32, 2], [48, 3], [64, 4], [80, 6], [96, 5]));
my $startup_bytes = pack('a4 v v V V V V V V', 'MIMG', 1, 32, 0, 0,
    length($startup_stack), 5, 0, 0) . $startup_relocations . $startup_stack;
my $startup_length = length($startup_bytes);
my ($output, $temporary) = tempfile('boot-module-XXXXXX', DIR => dirname($image), UNLINK => 1);
binmode($output);
my $header = pack('a8 V V Q< Q< Q< Q< Q< V V', "MNUBMOD\0", 5, 64,
    $resource_bytes, $resource_bytes + $configuration_length + $module_length + $platform_length + $startup_length, $image_bytes,
    $configuration_length, $module_length, $platform_length, $startup_length);
print {$output} $header or die "write boot descriptor: $!\n";
sub copy_exact {
    my ($source, $destination, $remaining) = @_;
    while ($remaining > 0) {
        my $read = read($source, my $buffer, $remaining < 1048576 ? $remaining : 1048576);
        die "short boot-module input\n" unless defined($read) && $read > 0;
        print {$destination} $buffer or die "write boot-module data: $!\n";
        $remaining -= $read;
    }
}
copy_exact($input, $output, $resource_bytes - 64) if defined $input;
print {$output} $configuration_bytes or die "write kernel configuration: $!\n";
print {$output} $module_bytes or die "write selected native modules: $!\n";
print {$output} $platform_bytes or die "write selected platform data: $!\n";
print {$output} $startup_bytes or die "write selected startup image: $!\n";
copy_exact($elf, $output, $image_bytes);
defined($input) && !close($input) and die "close $image: $!\n";
close($elf) or die "close $executable: $!\n";
close($output) or die "close boot module: $!\n";
chmod($mode, $temporary) == 1 or die "chmod boot module: $!\n";
rename($temporary, $image) or die "replace boot module $image: $!\n";
