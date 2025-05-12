require_relative '../lib/camdb'
require 'pry'

# db = CamDb.new()

require 'yaml'

# Combine data from axis and hanwha YAML files
data1 = YAML.load_file(File.join(__dir__, '../data/axis.yml'))
data2 = YAML.load_file(File.join(__dir__, '../data/hanwha.yml'))
data = data1 + data2

binding.pry